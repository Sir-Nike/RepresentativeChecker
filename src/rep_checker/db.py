"""SQLite database schema, connection management, and CRUD repository."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from rep_checker.auth import (
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)


class DomainError(Exception):
    """Base exception for domain and persistence errors."""


class NotFoundError(DomainError):
    """Raised when a referenced record does not exist."""


class ConflictError(DomainError):
    """Raised when a uniqueness or foreign-key constraint is violated."""


class ValidationError(DomainError):
    """Raised when domain validation rules fail."""


class AuthError(DomainError):
    """Raised when authentication fails."""


def format_code(prefix: str, record_id: int) -> str:
    """Format an integer primary key as a human-readable code (e.g. LOC0001)."""
    return f"{prefix}{record_id:04d}"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    location_id INTEGER NOT NULL,
    FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS representatives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    location_id INTEGER NOT NULL,
    FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rep_id INTEGER NOT NULL,
    doctor_id INTEGER NOT NULL,
    medicine_id INTEGER NOT NULL,
    sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
    location_id INTEGER NOT NULL,
    delivery_date TEXT NOT NULL,
    FOREIGN KEY (rep_id) REFERENCES representatives(id) ON DELETE RESTRICT,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE RESTRICT,
    FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE RESTRICT,
    FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS requirements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rep_id INTEGER NOT NULL,
    doctor_id INTEGER NOT NULL,
    medicine_id INTEGER NOT NULL,
    sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
    location_id INTEGER NOT NULL,
    required_date TEXT NOT NULL,
    FOREIGN KEY (rep_id) REFERENCES representatives(id) ON DELETE RESTRICT,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE RESTRICT,
    FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE RESTRICT,
    FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('manager', 'rep')),
    rep_id INTEGER UNIQUE,
    created_at TEXT NOT NULL,
    FOREIGN KEY (rep_id) REFERENCES representatives(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    requirement_id INTEGER NOT NULL,
    rep_id INTEGER NOT NULL,
    sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
    delivery_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    proof_filename TEXT NOT NULL,
    proof_original_name TEXT NOT NULL,
    proof_content_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    review_notes TEXT NOT NULL DEFAULT '',
    reviewed_by INTEGER,
    reviewed_at TEXT,
    transaction_id INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (requirement_id) REFERENCES requirements(id) ON DELETE CASCADE,
    FOREIGN KEY (rep_id) REFERENCES representatives(id) ON DELETE RESTRICT,
    FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_rep ON transactions(rep_id);
CREATE INDEX IF NOT EXISTS idx_requirements_rep ON requirements(rep_id);
CREATE INDEX IF NOT EXISTS idx_claims_rep ON claims(rep_id);
CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(status);
CREATE INDEX IF NOT EXISTS idx_claims_req ON claims(requirement_id);
"""


def _clean_name(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"{field_name} cannot be empty.")
    return cleaned


def _validate_iso_date(value: str | date) -> str:
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as exc:
        raise ValidationError("Date must be in YYYY-MM-DD format.") from exc


class Database:
    """Repository wrapping SQLite persistence for RepresentativeChecker."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON;")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def init_schema(self) -> None:
        with self.connect() as con:
            con.executescript(SCHEMA_SQL)

    # --- Users & Sessions ---

    def ensure_default_manager(self, username: str, password: str) -> None:
        """Create an initial manager account if no manager exists yet."""
        with self.connect() as con:
            row = con.execute("SELECT id FROM users WHERE role = 'manager' LIMIT 1").fetchone()
            if row is None:
                con.execute(
                    """
                    INSERT INTO users (username, password_hash, role, rep_id, created_at)
                    VALUES (?, ?, 'manager', NULL, ?)
                    """,
                    (_clean_name(username, "Username"), hash_password(password), _utc_iso()),
                )

    def create_user(
        self,
        username: str,
        password: str,
        role: str,
        rep_id: int | None = None,
    ) -> dict[str, Any]:
        cleaned_user = _clean_name(username, "Username").lower()
        if len(password) < 4:
            raise ValidationError("Password must be at least 4 characters.")
        if role not in ("manager", "rep"):
            raise ValidationError("Role must be 'manager' or 'rep'.")
        if role == "rep" and rep_id is None:
            raise ValidationError("Representative account must be linked to a representative.")
        if role == "manager" and rep_id is not None:
            raise ValidationError("Manager account cannot be linked to a representative.")

        with self.connect() as con:
            rep_name = None
            if rep_id is not None:
                rep = con.execute(
                    "SELECT id, name FROM representatives WHERE id = ?", (rep_id,)
                ).fetchone()
                if rep is None:
                    raise NotFoundError(f"Representative {rep_id} not found.")
                rep_name = rep["name"]
            try:
                cur = con.execute(
                    """
                    INSERT INTO users (username, password_hash, role, rep_id, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cleaned_user, hash_password(password), role, rep_id, _utc_iso()),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    f"Username '{cleaned_user}' already exists or representative already has an account."
                ) from exc
            user_id = int(cur.lastrowid)

        return {
            "id": user_id,
            "username": cleaned_user,
            "role": role,
            "rep_id": rep_id,
            "rep_name": rep_name,
        }

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT u.id, u.username, u.role, u.rep_id, r.name AS rep_name, u.created_at
                FROM users u
                LEFT JOIN representatives r ON u.rep_id = r.id
                ORDER BY u.id
                """
            ).fetchall()
        return [
            {
                "id": r["id"],
                "username": r["username"],
                "role": r["role"],
                "rep_id": r["rep_id"],
                "rep_name": r["rep_name"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def delete_user(self, user_id: int, acting_user_id: int) -> None:
        if user_id == acting_user_id:
            raise ValidationError("You cannot delete your own account while signed in.")
        with self.connect() as con:
            cur = con.execute("DELETE FROM users WHERE id = ?", (user_id,))
            if cur.rowcount == 0:
                raise NotFoundError(f"User {user_id} not found.")

    def authenticate_user(self, username: str, password: str) -> dict[str, Any]:
        cleaned = username.strip().lower()
        with self.connect() as con:
            row = con.execute(
                """
                SELECT u.id, u.username, u.password_hash, u.role, u.rep_id, r.name AS rep_name
                FROM users u
                LEFT JOIN representatives r ON u.rep_id = r.id
                WHERE lower(u.username) = ?
                """,
                (cleaned,),
            ).fetchone()
        if row is None or not verify_password(password, row["password_hash"]):
            raise AuthError("Invalid username or password.")
        return {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
            "rep_id": row["rep_id"],
            "rep_name": row["rep_name"],
        }

    def create_session(self, user_id: int, ttl_hours: int = 24) -> str:
        token = generate_session_token()
        token_hash = hash_session_token(token)
        now_iso = _utc_iso()
        expires_at = _utc_iso(_utc_now() + timedelta(hours=ttl_hours))
        with self.connect() as con:
            con.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso,))
            con.execute(
                "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
                (token_hash, user_id, expires_at),
            )
        return token

    def get_user_by_session(self, token: str) -> dict[str, Any] | None:
        token_hash = hash_session_token(token)
        now_iso = _utc_iso()
        with self.connect() as con:
            row = con.execute(
                """
                SELECT u.id, u.username, u.role, u.rep_id, r.name AS rep_name, s.expires_at
                FROM sessions s
                JOIN users u ON s.user_id = u.id
                LEFT JOIN representatives r ON u.rep_id = r.id
                WHERE s.token = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] < now_iso:
                con.execute("DELETE FROM sessions WHERE token = ?", (token_hash,))
                return None
        return {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
            "rep_id": row["rep_id"],
            "rep_name": row["rep_name"],
        }

    def delete_session(self, token: str) -> None:
        token_hash = hash_session_token(token)
        with self.connect() as con:
            con.execute("DELETE FROM sessions WHERE token = ?", (token_hash,))

    # --- Locations ---

    def list_locations(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT id, name FROM locations ORDER BY id").fetchall()
        return [
            {"id": r["id"], "code": format_code("LOC", r["id"]), "name": r["name"]} for r in rows
        ]

    def create_location(self, name: str) -> dict[str, Any]:
        cleaned = _clean_name(name, "Location name")
        try:
            with self.connect() as con:
                cur = con.execute("INSERT INTO locations (name) VALUES (?)", (cleaned,))
                loc_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Location '{cleaned}' already exists.") from exc
        return {"id": loc_id, "code": format_code("LOC", loc_id), "name": cleaned}

    def delete_location(self, location_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM locations WHERE id = ?", (location_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Location {location_id} not found.")
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                "Cannot delete location because it is referenced by other records."
            ) from exc

    # --- Medicines ---

    def list_medicines(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT id, name FROM medicines ORDER BY id").fetchall()
        return [
            {"id": r["id"], "code": format_code("MED", r["id"]), "name": r["name"]} for r in rows
        ]

    def create_medicine(self, name: str) -> dict[str, Any]:
        cleaned = _clean_name(name, "Medicine name")
        try:
            with self.connect() as con:
                cur = con.execute("INSERT INTO medicines (name) VALUES (?)", (cleaned,))
                med_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Medicine '{cleaned}' already exists.") from exc
        return {"id": med_id, "code": format_code("MED", med_id), "name": cleaned}

    def delete_medicine(self, medicine_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM medicines WHERE id = ?", (medicine_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Medicine {medicine_id} not found.")
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                "Cannot delete medicine because it is referenced by other records."
            ) from exc

    # --- Doctors ---

    def list_doctors(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT d.id, d.name, d.location_id, l.name AS location_name
                FROM doctors d
                JOIN locations l ON d.location_id = l.id
                ORDER BY d.id
                """
            ).fetchall()
        return [
            {
                "id": r["id"],
                "code": format_code("DOC", r["id"]),
                "name": r["name"],
                "location_id": r["location_id"],
                "location_name": r["location_name"],
            }
            for r in rows
        ]

    def create_doctor(self, name: str, location_id: int) -> dict[str, Any]:
        cleaned = _clean_name(name, "Doctor name")
        with self.connect() as con:
            loc = con.execute(
                "SELECT id, name FROM locations WHERE id = ?", (location_id,)
            ).fetchone()
            if loc is None:
                raise NotFoundError(f"Location {location_id} not found.")
            try:
                cur = con.execute(
                    "INSERT INTO doctors (name, location_id) VALUES (?, ?)",
                    (cleaned, location_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(f"Doctor '{cleaned}' already exists.") from exc
            doc_id = int(cur.lastrowid)
        return {
            "id": doc_id,
            "code": format_code("DOC", doc_id),
            "name": cleaned,
            "location_id": location_id,
            "location_name": loc["name"],
        }

    def delete_doctor(self, doctor_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM doctors WHERE id = ?", (doctor_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Doctor {doctor_id} not found.")
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                "Cannot delete doctor because they have transactions or requirements."
            ) from exc

    # --- Representatives ---

    def list_representatives(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT r.id, r.name, r.location_id, l.name AS location_name, u.username
                FROM representatives r
                JOIN locations l ON r.location_id = l.id
                LEFT JOIN users u ON u.rep_id = r.id
                ORDER BY r.id
                """
            ).fetchall()
        return [
            {
                "id": r["id"],
                "code": format_code("REP", r["id"]),
                "name": r["name"],
                "location_id": r["location_id"],
                "location_name": r["location_name"],
                "username": r["username"],
            }
            for r in rows
        ]

    def get_representative(self, rep_id: int) -> dict[str, Any]:
        with self.connect() as con:
            row = con.execute(
                """
                SELECT r.id, r.name, r.location_id, l.name AS location_name, u.username
                FROM representatives r
                JOIN locations l ON r.location_id = l.id
                LEFT JOIN users u ON u.rep_id = r.id
                WHERE r.id = ?
                """,
                (rep_id,),
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Representative {rep_id} not found.")
        return {
            "id": row["id"],
            "code": format_code("REP", row["id"]),
            "name": row["name"],
            "location_id": row["location_id"],
            "location_name": row["location_name"],
            "username": row["username"],
        }

    def create_representative(
        self,
        name: str,
        location_id: int,
        username: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        cleaned = _clean_name(name, "Representative name")
        cleaned_user: str | None = None
        if username or password:
            if not username or not password:
                raise ValidationError(
                    "Both username and password are required to create a rep login."
                )
            cleaned_user = _clean_name(username, "Username").lower()
            if len(password) < 4:
                raise ValidationError("Password must be at least 4 characters.")

        with self.connect() as con:
            loc = con.execute(
                "SELECT id, name FROM locations WHERE id = ?", (location_id,)
            ).fetchone()
            if loc is None:
                raise NotFoundError(f"Location {location_id} not found.")
            try:
                cur = con.execute(
                    "INSERT INTO representatives (name, location_id) VALUES (?, ?)",
                    (cleaned, location_id),
                )
                rep_id = int(cur.lastrowid)
                if cleaned_user and password:
                    con.execute(
                        """
                        INSERT INTO users (username, password_hash, role, rep_id, created_at)
                        VALUES (?, ?, 'rep', ?, ?)
                        """,
                        (cleaned_user, hash_password(password), rep_id, _utc_iso()),
                    )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    f"Representative '{cleaned}' or username already exists."
                ) from exc
        return {
            "id": rep_id,
            "code": format_code("REP", rep_id),
            "name": cleaned,
            "location_id": location_id,
            "location_name": loc["name"],
            "username": cleaned_user,
        }

    def delete_representative(self, rep_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM representatives WHERE id = ?", (rep_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Representative {rep_id} not found.")
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                "Cannot delete representative because they have transactions, requirements, or claims."
            ) from exc

    # --- Shared helper for Transactions & Requirements ---

    def _validate_assignment(
        self,
        con: sqlite3.Connection,
        rep_id: int,
        doctor_id: int,
        medicine_id: int,
        sample_count: int,
        entry_date: str | date,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], int, str, str]:
        if sample_count < 0:
            raise ValidationError("Sample count cannot be negative.")
        iso_date = _validate_iso_date(entry_date)

        rep = con.execute(
            """
            SELECT r.id, r.name, r.location_id, l.name AS location_name
            FROM representatives r
            JOIN locations l ON r.location_id = l.id
            WHERE r.id = ?
            """,
            (rep_id,),
        ).fetchone()
        if rep is None:
            raise NotFoundError(f"Representative {rep_id} not found.")

        doc = con.execute(
            "SELECT id, name, location_id FROM doctors WHERE id = ?",
            (doctor_id,),
        ).fetchone()
        if doc is None:
            raise NotFoundError(f"Doctor {doctor_id} not found.")

        med = con.execute(
            "SELECT id, name FROM medicines WHERE id = ?",
            (medicine_id,),
        ).fetchone()
        if med is None:
            raise NotFoundError(f"Medicine {medicine_id} not found.")

        if rep["location_id"] != doc["location_id"]:
            raise ValidationError("Representative and Doctor must belong to the same location.")

        return (
            dict(rep),
            dict(doc),
            dict(med),
            int(rep["location_id"]),
            str(rep["location_name"]),
            iso_date,
        )

    # --- Shared helpers for Transactions & Requirements ---

    def _list_deliveries(
        self,
        table: str,
        date_column: str,
        prefix: str,
        rep_id: int | None = None,
    ) -> list[dict[str, Any]]:
        query = f"""
            SELECT
                e.id,
                e.rep_id,
                r.name AS rep_name,
                e.doctor_id,
                d.name AS doctor_name,
                e.medicine_id,
                m.name AS medicine_name,
                e.sample_count,
                e.location_id,
                l.name AS location_name,
                e.{date_column} AS entry_date
            FROM {table} e
            JOIN representatives r ON e.rep_id = r.id
            JOIN doctors d ON e.doctor_id = d.id
            JOIN medicines m ON e.medicine_id = m.id
            JOIN locations l ON e.location_id = l.id
        """
        params: tuple[Any, ...] = ()
        if rep_id is not None:
            query += " WHERE e.rep_id = ?"
            params = (rep_id,)
        query += f" ORDER BY e.{date_column} DESC, e.id DESC"

        with self.connect() as con:
            rows = con.execute(query, params).fetchall()
        return [
            {
                "id": r["id"],
                "code": format_code(prefix, r["id"]),
                "rep_id": r["rep_id"],
                "rep_name": r["rep_name"],
                "doctor_id": r["doctor_id"],
                "doctor_name": r["doctor_name"],
                "medicine_id": r["medicine_id"],
                "medicine_name": r["medicine_name"],
                "sample_count": r["sample_count"],
                "location_id": r["location_id"],
                "location_name": r["location_name"],
                "date": r["entry_date"],
            }
            for r in rows
        ]

    def _create_delivery(
        self,
        table: str,
        date_column: str,
        prefix: str,
        rep_id: int,
        doctor_id: int,
        medicine_id: int,
        sample_count: int,
        entry_date: str | date,
    ) -> dict[str, Any]:
        with self.connect() as con:
            rep, doc, med, loc_id, loc_name, iso_date = self._validate_assignment(
                con, rep_id, doctor_id, medicine_id, sample_count, entry_date
            )
            cur = con.execute(
                f"""
                INSERT INTO {table}
                    (rep_id, doctor_id, medicine_id, sample_count, location_id, {date_column})
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (rep_id, doctor_id, medicine_id, sample_count, loc_id, iso_date),
            )
            record_id = int(cur.lastrowid)
        return {
            "id": record_id,
            "code": format_code(prefix, record_id),
            "rep_id": rep_id,
            "rep_name": rep["name"],
            "doctor_id": doctor_id,
            "doctor_name": doc["name"],
            "medicine_id": medicine_id,
            "medicine_name": med["name"],
            "sample_count": sample_count,
            "location_id": loc_id,
            "location_name": loc_name,
            "date": iso_date,
        }

    # --- Transactions ---

    def list_transactions(self, rep_id: int | None = None) -> list[dict[str, Any]]:
        return self._list_deliveries("transactions", "delivery_date", "TRA", rep_id=rep_id)

    def create_transaction(
        self,
        rep_id: int,
        doctor_id: int,
        medicine_id: int,
        sample_count: int,
        delivery_date: str | date,
    ) -> dict[str, Any]:
        return self._create_delivery(
            "transactions",
            "delivery_date",
            "TRA",
            rep_id,
            doctor_id,
            medicine_id,
            sample_count,
            delivery_date,
        )

    def delete_transaction(self, transaction_id: int) -> None:
        with self.connect() as con:
            cur = con.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
            if cur.rowcount == 0:
                raise NotFoundError(f"Transaction {transaction_id} not found.")

    # --- Requirements ---

    def list_requirements(self, rep_id: int | None = None) -> list[dict[str, Any]]:
        return self._list_deliveries("requirements", "required_date", "REQ", rep_id=rep_id)

    def list_rep_requirements_with_status(self, rep_id: int) -> list[dict[str, Any]]:
        """List a rep's assigned requirements annotated with latest claim status."""
        requirements = self.list_requirements(rep_id=rep_id)
        with self.connect() as con:
            claim_rows = con.execute(
                """
                SELECT id, requirement_id, status, review_notes, created_at
                FROM claims
                WHERE rep_id = ?
                ORDER BY id DESC
                """,
                (rep_id,),
            ).fetchall()

        latest_by_req: dict[int, sqlite3.Row] = {}
        for row in claim_rows:
            req_id = row["requirement_id"]
            if req_id not in latest_by_req:
                latest_by_req[req_id] = row

        result = []
        for req in requirements:
            latest = latest_by_req.get(req["id"])
            result.append(
                {
                    **req,
                    "claim_status": latest["status"] if latest else "unclaimed",
                    "latest_claim_id": latest["id"] if latest else None,
                    "latest_review_notes": latest["review_notes"] if latest else "",
                }
            )
        return result

    def create_requirement(
        self,
        rep_id: int,
        doctor_id: int,
        medicine_id: int,
        sample_count: int,
        required_date: str | date,
    ) -> dict[str, Any]:
        return self._create_delivery(
            "requirements",
            "required_date",
            "REQ",
            rep_id,
            doctor_id,
            medicine_id,
            sample_count,
            required_date,
        )

    def delete_requirement(self, requirement_id: int) -> None:
        with self.connect() as con:
            cur = con.execute("DELETE FROM requirements WHERE id = ?", (requirement_id,))
            if cur.rowcount == 0:
                raise NotFoundError(f"Requirement {requirement_id} not found.")

    # --- Claims & Verification ---

    def _serialize_claim(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "code": format_code("CLM", row["id"]),
            "requirement_id": row["requirement_id"],
            "requirement_code": format_code("REQ", row["requirement_id"]),
            "rep_id": row["rep_id"],
            "rep_name": row["rep_name"],
            "doctor_id": row["doctor_id"],
            "doctor_name": row["doctor_name"],
            "medicine_id": row["medicine_id"],
            "medicine_name": row["medicine_name"],
            "location_name": row["location_name"],
            "required_sample_count": row["required_sample_count"],
            "required_date": row["required_date"],
            "sample_count": row["sample_count"],
            "delivery_date": row["delivery_date"],
            "notes": row["notes"],
            "proof_filename": row["proof_filename"],
            "proof_original_name": row["proof_original_name"],
            "proof_content_type": row["proof_content_type"],
            "proof_url": f"/api/claims/{row['id']}/proof",
            "status": row["status"],
            "review_notes": row["review_notes"],
            "reviewed_by_username": row["reviewed_by_username"],
            "reviewed_at": row["reviewed_at"],
            "transaction_id": row["transaction_id"],
            "transaction_code": (
                format_code("TRA", row["transaction_id"])
                if row["transaction_id"] is not None
                else None
            ),
            "created_at": row["created_at"],
        }

    _CLAIM_SELECT_SQL = """
        SELECT
            c.id,
            c.requirement_id,
            c.rep_id,
            r.name AS rep_name,
            req.doctor_id,
            d.name AS doctor_name,
            req.medicine_id,
            m.name AS medicine_name,
            l.name AS location_name,
            req.sample_count AS required_sample_count,
            req.required_date,
            c.sample_count,
            c.delivery_date,
            c.notes,
            c.proof_filename,
            c.proof_original_name,
            c.proof_content_type,
            c.status,
            c.review_notes,
            reviewer.username AS reviewed_by_username,
            c.reviewed_at,
            c.transaction_id,
            c.created_at
        FROM claims c
        JOIN requirements req ON c.requirement_id = req.id
        JOIN representatives r ON c.rep_id = r.id
        JOIN doctors d ON req.doctor_id = d.id
        JOIN medicines m ON req.medicine_id = m.id
        JOIN locations l ON req.location_id = l.id
        LEFT JOIN users reviewer ON c.reviewed_by = reviewer.id
    """

    def create_claim(
        self,
        requirement_id: int,
        rep_id: int,
        sample_count: int,
        delivery_date: str | date,
        notes: str,
        proof_filename: str,
        proof_original_name: str,
        proof_content_type: str,
    ) -> dict[str, Any]:
        if sample_count < 0:
            raise ValidationError("Sample count cannot be negative.")
        iso_date = _validate_iso_date(delivery_date)

        with self.connect() as con:
            req = con.execute(
                "SELECT id, rep_id FROM requirements WHERE id = ?",
                (requirement_id,),
            ).fetchone()
            if req is None:
                raise NotFoundError(f"Requirement {requirement_id} not found.")
            if int(req["rep_id"]) != rep_id:
                raise ValidationError(
                    "You can only submit claims for your own assigned requirements."
                )

            existing = con.execute(
                """
                SELECT id, status FROM claims
                WHERE requirement_id = ? AND status IN ('pending', 'approved')
                LIMIT 1
                """,
                (requirement_id,),
            ).fetchone()
            if existing is not None:
                raise ConflictError(f"Requirement already has a {existing['status']} claim.")

            cur = con.execute(
                """
                INSERT INTO claims (
                    requirement_id, rep_id, sample_count, delivery_date, notes,
                    proof_filename, proof_original_name, proof_content_type,
                    status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    requirement_id,
                    rep_id,
                    sample_count,
                    iso_date,
                    notes.strip(),
                    proof_filename,
                    proof_original_name,
                    proof_content_type,
                    _utc_iso(),
                ),
            )
            claim_id = int(cur.lastrowid)
            row = con.execute(self._CLAIM_SELECT_SQL + " WHERE c.id = ?", (claim_id,)).fetchone()
        return self._serialize_claim(row)

    def get_claim(self, claim_id: int) -> dict[str, Any]:
        with self.connect() as con:
            row = con.execute(self._CLAIM_SELECT_SQL + " WHERE c.id = ?", (claim_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"Claim {claim_id} not found.")
        return self._serialize_claim(row)

    def list_claims(
        self,
        status: str | None = None,
        rep_id: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if status is not None:
            if status not in ("pending", "approved", "rejected"):
                raise ValidationError("Status must be 'pending', 'approved', or 'rejected'.")
            clauses.append("c.status = ?")
            params.append(status)
        if rep_id is not None:
            clauses.append("c.rep_id = ?")
            params.append(rep_id)

        query = self._CLAIM_SELECT_SQL
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY CASE c.status WHEN 'pending' THEN 0 ELSE 1 END, c.id DESC"

        with self.connect() as con:
            rows = con.execute(query, tuple(params)).fetchall()
        return [self._serialize_claim(r) for r in rows]

    def review_claim(
        self,
        claim_id: int,
        decision: str,
        reviewer_user_id: int,
        review_notes: str = "",
    ) -> dict[str, Any]:
        if decision not in ("approved", "rejected"):
            raise ValidationError("Decision must be 'approved' or 'rejected'.")

        with self.connect() as con:
            claim = con.execute(
                """
                SELECT
                    c.id, c.status, c.rep_id, c.sample_count, c.delivery_date,
                    req.doctor_id, req.medicine_id, req.location_id
                FROM claims c
                JOIN requirements req ON c.requirement_id = req.id
                WHERE c.id = ?
                """,
                (claim_id,),
            ).fetchone()
            if claim is None:
                raise NotFoundError(f"Claim {claim_id} not found.")
            if claim["status"] != "pending":
                raise ConflictError(f"Claim has already been {claim['status']}.")

            transaction_id: int | None = None
            if decision == "approved":
                cur = con.execute(
                    """
                    INSERT INTO transactions (
                        rep_id, doctor_id, medicine_id, sample_count, location_id, delivery_date
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        claim["rep_id"],
                        claim["doctor_id"],
                        claim["medicine_id"],
                        claim["sample_count"],
                        claim["location_id"],
                        claim["delivery_date"],
                    ),
                )
                transaction_id = int(cur.lastrowid)

            con.execute(
                """
                UPDATE claims
                SET status = ?, review_notes = ?, reviewed_by = ?, reviewed_at = ?, transaction_id = ?
                WHERE id = ?
                """,
                (
                    decision,
                    review_notes.strip(),
                    reviewer_user_id,
                    _utc_iso(),
                    transaction_id,
                    claim_id,
                ),
            )
            updated = con.execute(
                self._CLAIM_SELECT_SQL + " WHERE c.id = ?", (claim_id,)
            ).fetchone()
        return self._serialize_claim(updated)
