"""Database schema, connection pooling (PostgreSQL & SQLite), and CRUD repository."""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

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


_INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)


def format_code(prefix: str, record_id: int) -> str:
    """Format an integer primary key as a human-readable code (e.g. LOC0001)."""
    return f"{prefix}{record_id:04d}"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    latitude REAL,
    longitude REAL,
    radius_km REAL NOT NULL DEFAULT 25.0
);

CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    location_id INTEGER NOT NULL,
    latitude REAL,
    longitude REAL,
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
    created_by INTEGER,
    FOREIGN KEY (rep_id) REFERENCES representatives(id) ON DELETE RESTRICT,
    FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE RESTRICT,
    FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE RESTRICT,
    FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'manager', 'rep')),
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
    latitude REAL,
    longitude REAL,
    location_accuracy_m REAL,
    distance_km REAL,
    location_verified INTEGER,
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

CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bucket_key TEXT NOT NULL,
    attempted_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS bug_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    reporter_email TEXT NOT NULL,
    reporter_role TEXT NOT NULL,
    device_info TEXT NOT NULL,
    surface TEXT NOT NULL CHECK (surface IN ('app', 'website')),
    description TEXT NOT NULL,
    attachment_filename TEXT,
    attachment_original_name TEXT,
    attachment_content_type TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'resolved')),
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS uploaded_files (
    filename TEXT PRIMARY KEY,
    content_type TEXT NOT NULL,
    data BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_rep ON transactions(rep_id);
CREATE INDEX IF NOT EXISTS idx_requirements_rep ON requirements(rep_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_requirements_unique
    ON requirements(rep_id, doctor_id, medicine_id, required_date);
CREATE INDEX IF NOT EXISTS idx_claims_rep ON claims(rep_id);
CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(status);
CREATE INDEX IF NOT EXISTS idx_claims_req ON claims(requirement_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_claims_active_req
    ON claims(requirement_id)
    WHERE status IN ('pending', 'approved');
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_bucket ON login_attempts(bucket_key, attempted_at);
CREATE INDEX IF NOT EXISTS idx_users_lower_email ON users(lower(email));
CREATE INDEX IF NOT EXISTS idx_bug_reports_status ON bug_reports(status);
"""

PG_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS locations (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        latitude DOUBLE PRECISION,
        longitude DOUBLE PRECISION,
        radius_km DOUBLE PRECISION NOT NULL DEFAULT 25.0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doctors (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE RESTRICT,
        latitude DOUBLE PRECISION,
        longitude DOUBLE PRECISION
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS representatives (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS medicines (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'manager', 'rep')),
        rep_id INTEGER UNIQUE REFERENCES representatives(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        rep_id INTEGER NOT NULL REFERENCES representatives(id) ON DELETE RESTRICT,
        doctor_id INTEGER NOT NULL REFERENCES doctors(id) ON DELETE RESTRICT,
        medicine_id INTEGER NOT NULL REFERENCES medicines(id) ON DELETE RESTRICT,
        sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
        location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE RESTRICT,
        delivery_date TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS requirements (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        rep_id INTEGER NOT NULL REFERENCES representatives(id) ON DELETE RESTRICT,
        doctor_id INTEGER NOT NULL REFERENCES doctors(id) ON DELETE RESTRICT,
        medicine_id INTEGER NOT NULL REFERENCES medicines(id) ON DELETE RESTRICT,
        sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
        location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE RESTRICT,
        required_date TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS claims (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        requirement_id INTEGER NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
        rep_id INTEGER NOT NULL REFERENCES representatives(id) ON DELETE RESTRICT,
        sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
        delivery_date TEXT NOT NULL,
        notes TEXT NOT NULL DEFAULT '',
        proof_filename TEXT NOT NULL,
        proof_original_name TEXT NOT NULL,
        proof_content_type TEXT NOT NULL,
        latitude DOUBLE PRECISION,
        longitude DOUBLE PRECISION,
        location_accuracy_m DOUBLE PRECISION,
        distance_km DOUBLE PRECISION,
        location_verified BOOLEAN,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
        review_notes TEXT NOT NULL DEFAULT '',
        reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        reviewed_at TEXT,
        transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS login_attempts (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        bucket_key TEXT NOT NULL,
        attempted_at DOUBLE PRECISION NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bug_reports (
        id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        reporter_email TEXT NOT NULL,
        reporter_role TEXT NOT NULL,
        device_info TEXT NOT NULL,
        surface TEXT NOT NULL CHECK (surface IN ('app', 'website')),
        description TEXT NOT NULL,
        attachment_filename TEXT,
        attachment_original_name TEXT,
        attachment_content_type TEXT,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'resolved')),
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS uploaded_files (
        filename TEXT PRIMARY KEY,
        content_type TEXT NOT NULL,
        data BYTEA NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_transactions_rep ON transactions(rep_id)",
    "CREATE INDEX IF NOT EXISTS idx_requirements_rep ON requirements(rep_id)",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_requirements_unique
        ON requirements(rep_id, doctor_id, medicine_id, required_date)
    """,
    "CREATE INDEX IF NOT EXISTS idx_claims_rep ON claims(rep_id)",
    "CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(status)",
    "CREATE INDEX IF NOT EXISTS idx_claims_req ON claims(requirement_id)",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_claims_active_req
        ON claims(requirement_id)
        WHERE status IN ('pending', 'approved')
    """,
    "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_login_attempts_bucket ON login_attempts(bucket_key, attempted_at)",
    "CREATE INDEX IF NOT EXISTS idx_users_lower_email ON users(lower(email))",
    "CREATE INDEX IF NOT EXISTS idx_bug_reports_status ON bug_reports(status)",
)


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_name(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"{field_name} cannot be empty.")
    return cleaned


def _clean_email(value: str, field_name: str = "Email") -> str:
    cleaned = value.strip().lower()
    if not cleaned:
        raise ValidationError(f"{field_name} cannot be empty.")
    if len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise ValidationError(f"{field_name} must be a valid email address.")
    return cleaned


def _validate_password(password: str, field_name: str = "Password") -> None:
    if len(password) < 4:
        raise ValidationError(f"{field_name} must be at least 4 characters.")
    if len(password) > 128:
        raise ValidationError(f"{field_name} cannot exceed 128 characters.")


def _validate_iso_date(value: str | date) -> str:
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as exc:
        raise ValidationError("Date must be in YYYY-MM-DD format.") from exc


def _validate_coords(
    latitude: float | None,
    longitude: float | None,
) -> tuple[float | None, float | None]:
    if (latitude is None) != (longitude is None):
        raise ValidationError("Both latitude and longitude must be provided together.")
    if latitude is None or longitude is None:
        return None, None
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        raise ValidationError("Latitude and longitude must be finite numbers.")
    if not (-90.0 <= latitude <= 90.0):
        raise ValidationError("Latitude must be between -90 and 90 degrees.")
    if not (-180.0 <= longitude <= 180.0):
        raise ValidationError("Longitude must be between -180 and 180 degrees.")
    return float(latitude), float(longitude)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two WGS-84 coordinates."""
    earth_radius_km = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    a = min(1.0, max(0.0, a))
    return 2.0 * earth_radius_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


CLINIC_RADIUS_KM = 2.0
MAX_ACCURACY_BUFFER_KM = 0.5
_DUMMY_PASSWORD_HASH = hash_password("repchecker-timing-pad-not-a-real-password")


def _adapt_sql_for_postgres(sql: str) -> str:
    """Convert SQLite `?` parameter placeholders to psycopg `%s` placeholders."""
    return sql.replace("%", "%%").replace("?", "%s")


class _CompatConnection:
    """Thin adapter normalizing SQL execution across PostgreSQL (psycopg) and SQLite."""

    def __init__(self, raw: Any, *, is_postgres: bool) -> None:
        self._raw = raw
        self.is_postgres = is_postgres

    def for_update(self, alias: str | None = None) -> str:
        if not self.is_postgres:
            return ""
        return f" FOR UPDATE OF {alias}" if alias else " FOR UPDATE"

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if self.is_postgres:
            return self._raw.execute(_adapt_sql_for_postgres(sql), tuple(params))
        return self._raw.execute(sql, tuple(params))

    def insert_returning_id(self, sql: str, params: Sequence[Any] = ()) -> int:
        if self.is_postgres:
            pg_sql = _adapt_sql_for_postgres(sql.rstrip().rstrip(";")) + " RETURNING id"
            row = self._raw.execute(pg_sql, tuple(params)).fetchone()
            return int(row["id"])
        cur = self._raw.execute(sql, tuple(params))
        return int(cur.lastrowid)


class Database:
    """Repository supporting PostgreSQL (pooled via psycopg_pool) and SQLite."""

    def __init__(
        self,
        db_url: str | Path,
        *,
        pool_min: int = 2,
        pool_max: int = 20,
    ) -> None:
        raw_url = str(db_url)
        self.db_url = raw_url
        self.is_postgres = raw_url.startswith(("postgresql://", "postgres://"))
        self._pool: ConnectionPool | None = None
        self.db_path: Path | None = None

        if self.is_postgres:
            self._pool = ConnectionPool(
                conninfo=raw_url,
                min_size=pool_min,
                max_size=pool_max,
                kwargs={"row_factory": dict_row},
                open=True,
            )
        else:
            cleaned_path = raw_url.removeprefix("sqlite:///")
            self.db_path = Path(cleaned_path)
            if str(self.db_path) != ":memory:":
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def close(self) -> None:
        """Close the PostgreSQL connection pool if active."""
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    @contextmanager
    def connect(self, *, immediate: bool = False) -> Iterator[_CompatConnection]:
        if self.is_postgres:
            assert self._pool is not None
            with self._pool.connection() as raw_con:
                try:
                    yield _CompatConnection(raw_con, is_postgres=True)
                    raw_con.commit()
                except Exception:
                    raw_con.rollback()
                    raise
            return

        assert self.db_path is not None
        raw_con = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None if immediate else "",
        )
        raw_con.row_factory = sqlite3.Row
        raw_con.execute("PRAGMA foreign_keys = ON;")
        raw_con.execute("PRAGMA busy_timeout = 30000;")
        if immediate:
            raw_con.execute("BEGIN IMMEDIATE;")
        try:
            yield _CompatConnection(raw_con, is_postgres=False)
            if immediate:
                raw_con.execute("COMMIT;")
            else:
                raw_con.commit()
        except Exception:
            if immediate:
                if raw_con.in_transaction:
                    raw_con.execute("ROLLBACK;")
            else:
                raw_con.rollback()
            raise
        finally:
            raw_con.close()

    def init_schema(self) -> None:
        if self.is_postgres:
            with self.connect() as con:
                # Serialize concurrent multi-worker DDL startup via transaction-scoped advisory lock
                con.execute("SELECT pg_advisory_xact_lock(847291043)")
                for stmt in PG_SCHEMA_STATEMENTS:
                    if "CREATE TABLE" in stmt:
                        con.execute(stmt)
                self._ensure_pg_columns(con)
                for stmt in PG_SCHEMA_STATEMENTS:
                    if "CREATE TABLE" not in stmt:
                        con.execute(stmt)
            return

        with self.connect() as con:
            if str(self.db_path) != ":memory:":
                con._raw.execute("PRAGMA journal_mode = WAL;")
            self._migrate_sqlite_legacy_columns(con._raw)
            con._raw.executescript(SQLITE_SCHEMA_SQL)
            self._ensure_sqlite_columns(
                con._raw,
                "locations",
                {
                    "latitude": "REAL",
                    "longitude": "REAL",
                    "radius_km": "REAL NOT NULL DEFAULT 25.0",
                },
            )
            self._ensure_sqlite_columns(
                con._raw,
                "doctors",
                {"latitude": "REAL", "longitude": "REAL"},
            )
            self._ensure_sqlite_columns(
                con._raw,
                "requirements",
                {"created_by": "INTEGER"},
            )
            self._ensure_sqlite_columns(
                con._raw,
                "claims",
                {
                    "latitude": "REAL",
                    "longitude": "REAL",
                    "location_accuracy_m": "REAL",
                    "distance_km": "REAL",
                    "location_verified": "INTEGER",
                },
            )

    @staticmethod
    def _pg_has_column(con: _CompatConnection, table: str, column: str) -> bool:
        return (
            con.execute(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?
                """,
                (table, column),
            ).fetchone()
            is not None
        )

    @classmethod
    def _ensure_pg_columns(cls, con: _CompatConnection) -> None:
        if cls._pg_has_column(con, "users", "username") and not cls._pg_has_column(
            con, "users", "email"
        ):
            con.execute("DROP INDEX IF EXISTS idx_users_lower_username")
            con.execute("ALTER TABLE users RENAME COLUMN username TO email")

        if cls._pg_has_column(con, "bug_reports", "reporter_username") and not cls._pg_has_column(
            con, "bug_reports", "reporter_email"
        ):
            con.execute("ALTER TABLE bug_reports RENAME COLUMN reporter_username TO reporter_email")

        alters = (
            "ALTER TABLE locations ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION",
            "ALTER TABLE locations ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION",
            "ALTER TABLE locations ADD COLUMN IF NOT EXISTS radius_km DOUBLE PRECISION NOT NULL DEFAULT 25.0",
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION",
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION",
            "ALTER TABLE requirements ADD COLUMN IF NOT EXISTS created_by INTEGER REFERENCES users(id) ON DELETE SET NULL",
            "ALTER TABLE claims ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION",
            "ALTER TABLE claims ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION",
            "ALTER TABLE claims ADD COLUMN IF NOT EXISTS location_accuracy_m DOUBLE PRECISION",
            "ALTER TABLE claims ADD COLUMN IF NOT EXISTS distance_km DOUBLE PRECISION",
            "ALTER TABLE claims ADD COLUMN IF NOT EXISTS location_verified BOOLEAN",
        )
        for stmt in alters:
            con.execute(stmt)

    @staticmethod
    def _migrate_sqlite_legacy_columns(con: sqlite3.Connection) -> None:
        user_cols = {row["name"] for row in con.execute("PRAGMA table_info(users)").fetchall()}
        if "username" in user_cols and "email" not in user_cols:
            con.execute("DROP INDEX IF EXISTS idx_users_lower_username")
            con.execute("ALTER TABLE users RENAME COLUMN username TO email")
        bug_cols = {row["name"] for row in con.execute("PRAGMA table_info(bug_reports)").fetchall()}
        if "reporter_username" in bug_cols and "reporter_email" not in bug_cols:
            con.execute("ALTER TABLE bug_reports RENAME COLUMN reporter_username TO reporter_email")

    @staticmethod
    def _ensure_sqlite_columns(
        con: sqlite3.Connection, table: str, columns: dict[str, str]
    ) -> None:
        existing = {row["name"] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
        for col_name, col_def in columns.items():
            if col_name not in existing:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    # --- Distributed Login Rate Limiting ---

    def check_login_rate_limit(
        self,
        bucket_key: str,
        *,
        window_seconds: float = 300.0,
        max_attempts: int = 10,
    ) -> bool:
        """Return True if the bucket has reached or exceeded max_attempts within window_seconds."""
        cutoff = _utc_now().timestamp() - window_seconds
        with self.connect() as con:
            con.execute(
                "DELETE FROM login_attempts WHERE bucket_key = ? AND attempted_at < ?",
                (bucket_key, cutoff),
            )
            row = con.execute(
                "SELECT COUNT(*) AS cnt FROM login_attempts WHERE bucket_key = ? AND attempted_at >= ?",
                (bucket_key, cutoff),
            ).fetchone()
        return int(row["cnt"]) >= max_attempts

    def record_login_failure(self, bucket_key: str) -> None:
        with self.connect() as con:
            con.execute(
                "INSERT INTO login_attempts (bucket_key, attempted_at) VALUES (?, ?)",
                (bucket_key, _utc_now().timestamp()),
            )

    def clear_login_failures(self, bucket_key: str) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM login_attempts WHERE bucket_key = ?", (bucket_key,))

    # --- Users & Sessions ---

    def ensure_default_admin(self, email: str, password: str) -> None:
        """Create an initial admin account if no admin exists yet, and migrate legacy 'admin' handle."""
        cleaned_email = _clean_email(email, "Admin email")
        _validate_password(password, "Admin password")
        with self.connect(immediate=True) as con:
            row = con.execute(
                f"SELECT id, email FROM users WHERE role = 'admin' LIMIT 1{con.for_update()}"
            ).fetchone()
            if row is not None:
                current_email = (row["email"] or "").lower()
                # Upgrade legacy non-email or placeholder default admin to configured admin email
                if "@" not in current_email or (
                    current_email == "admin@repchecker.local"
                    and cleaned_email != "admin@repchecker.local"
                ):
                    collision = con.execute(
                        "SELECT id FROM users WHERE lower(email) = ? AND id != ?",
                        (cleaned_email, row["id"]),
                    ).fetchone()
                    if collision is None:
                        con.execute(
                            "UPDATE users SET email = ?, password_hash = ? WHERE id = ?",
                            (cleaned_email, hash_password(password), row["id"]),
                        )
                        con.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
                return
            legacy = con.execute(
                f"""
                SELECT id FROM users
                WHERE lower(email) IN (?, 'admin')
                ORDER BY CASE WHEN lower(email) = ? THEN 0 ELSE 1 END
                LIMIT 1{con.for_update()}
                """,
                (cleaned_email, cleaned_email),
            ).fetchone()
            if legacy is not None:
                con.execute(
                    "UPDATE users SET email = ?, password_hash = ?, role = 'admin', rep_id = NULL WHERE id = ?",
                    (cleaned_email, hash_password(password), legacy["id"]),
                )
                con.execute("DELETE FROM sessions WHERE user_id = ?", (legacy["id"],))
                return
            if con.is_postgres:
                con.execute(
                    """
                    INSERT INTO users (email, password_hash, role, rep_id, created_at)
                    VALUES (?, ?, 'admin', NULL, ?)
                    ON CONFLICT (email) DO NOTHING
                    """,
                    (cleaned_email, hash_password(password), _utc_iso()),
                )
            else:
                con.execute(
                    """
                    INSERT OR IGNORE INTO users (email, password_hash, role, rep_id, created_at)
                    VALUES (?, ?, 'admin', NULL, ?)
                    """,
                    (cleaned_email, hash_password(password), _utc_iso()),
                )

    def ensure_default_manager(self, email: str, password: str) -> None:
        """Backward-compatible alias that ensures the default admin account."""
        self.ensure_default_admin(email, password)

    def create_user(
        self,
        email: str,
        password: str,
        role: str,
        rep_id: int | None = None,
    ) -> dict[str, Any]:
        cleaned_email = _clean_email(email, "Email")
        _validate_password(password)
        if role not in ("admin", "manager", "rep"):
            raise ValidationError("Role must be 'admin', 'manager', or 'rep'.")
        if role == "rep" and rep_id is None:
            raise ValidationError("Representative account must be linked to a representative.")
        if role in ("admin", "manager") and rep_id is not None:
            raise ValidationError("Admin or manager account cannot be linked to a representative.")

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
                user_id = con.insert_returning_id(
                    """
                    INSERT INTO users (email, password_hash, role, rep_id, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cleaned_email, hash_password(password), role, rep_id, _utc_iso()),
                )
            except _INTEGRITY_ERRORS as exc:
                raise ConflictError(
                    f"Email '{cleaned_email}' already exists or representative already has an account."
                ) from exc

        return {
            "id": user_id,
            "email": cleaned_email,
            "role": role,
            "rep_id": rep_id,
            "rep_name": rep_name,
        }

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT u.id, u.email, u.role, u.rep_id, r.name AS rep_name, u.created_at
                FROM users u
                LEFT JOIN representatives r ON u.rep_id = r.id
                ORDER BY u.id
                """
            ).fetchall()
        return [
            {
                "id": r["id"],
                "email": r["email"],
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

    def authenticate_user(self, email: str, password: str) -> dict[str, Any]:
        cleaned = email.strip().lower()
        with self.connect() as con:
            row = con.execute(
                """
                SELECT u.id, u.email, u.password_hash, u.role, u.rep_id, r.name AS rep_name
                FROM users u
                LEFT JOIN representatives r ON u.rep_id = r.id
                WHERE lower(u.email) = ?
                """,
                (cleaned,),
            ).fetchone()
        if row is None:
            verify_password(password, _DUMMY_PASSWORD_HASH)
            raise AuthError("Invalid email or password.")
        if not verify_password(password, row["password_hash"]):
            raise AuthError("Invalid email or password.")
        return {
            "id": row["id"],
            "email": row["email"],
            "role": row["role"],
            "rep_id": row["rep_id"],
            "rep_name": row["rep_name"],
        }

    def change_password(
        self,
        user_id: int,
        current_password: str,
        new_password: str,
        keep_session_token: str | None = None,
    ) -> None:
        _validate_password(new_password, "New password")
        with self.connect(immediate=True) as con:
            row = con.execute(
                f"SELECT id, password_hash FROM users WHERE id = ?{con.for_update()}",
                (user_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"User {user_id} not found.")
            if not verify_password(current_password, row["password_hash"]):
                raise AuthError("Current password is incorrect.")
            con.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(new_password), user_id),
            )
            if keep_session_token:
                keep_hash = hash_session_token(keep_session_token)
                con.execute(
                    "DELETE FROM sessions WHERE user_id = ? AND token != ?",
                    (user_id, keep_hash),
                )
            else:
                con.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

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
        if not token:
            return None
        token_hash = hash_session_token(token)
        now_iso = _utc_iso()
        with self.connect() as con:
            row = con.execute(
                """
                SELECT s.expires_at, u.id, u.email, u.role, u.rep_id, r.name AS rep_name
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
            "email": row["email"],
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
            rows = con.execute(
                "SELECT id, name, latitude, longitude, radius_km FROM locations ORDER BY id"
            ).fetchall()
        return [
            {
                "id": r["id"],
                "code": format_code("LOC", r["id"]),
                "name": r["name"],
                "latitude": r["latitude"],
                "longitude": r["longitude"],
                "radius_km": r["radius_km"],
            }
            for r in rows
        ]

    def create_location(
        self,
        name: str,
        latitude: float | None = None,
        longitude: float | None = None,
        radius_km: float = 25.0,
    ) -> dict[str, Any]:
        cleaned = _clean_name(name, "Location name")
        lat, lon = _validate_coords(latitude, longitude)
        if not math.isfinite(radius_km) or radius_km <= 0:
            raise ValidationError("Verification radius must be a finite number greater than 0 km.")
        try:
            with self.connect() as con:
                loc_id = con.insert_returning_id(
                    "INSERT INTO locations (name, latitude, longitude, radius_km) VALUES (?, ?, ?, ?)",
                    (cleaned, lat, lon, float(radius_km)),
                )
        except _INTEGRITY_ERRORS as exc:
            raise ConflictError(f"Location '{cleaned}' already exists.") from exc
        return {
            "id": loc_id,
            "code": format_code("LOC", loc_id),
            "name": cleaned,
            "latitude": lat,
            "longitude": lon,
            "radius_km": float(radius_km),
        }

    def delete_location(self, location_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM locations WHERE id = ?", (location_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Location {location_id} not found.")
        except _INTEGRITY_ERRORS as exc:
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
                med_id = con.insert_returning_id(
                    "INSERT INTO medicines (name) VALUES (?)", (cleaned,)
                )
        except _INTEGRITY_ERRORS as exc:
            raise ConflictError(f"Medicine '{cleaned}' already exists.") from exc
        return {"id": med_id, "code": format_code("MED", med_id), "name": cleaned}

    def delete_medicine(self, medicine_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM medicines WHERE id = ?", (medicine_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Medicine {medicine_id} not found.")
        except _INTEGRITY_ERRORS as exc:
            raise ConflictError(
                "Cannot delete medicine because it is referenced by other records."
            ) from exc

    # --- Doctors ---

    def list_doctors(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT d.id, d.name, d.location_id, d.latitude, d.longitude, l.name AS location_name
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
                "latitude": r["latitude"],
                "longitude": r["longitude"],
            }
            for r in rows
        ]

    def create_doctor(
        self,
        name: str,
        location_id: int,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> dict[str, Any]:
        cleaned = _clean_name(name, "Doctor name")
        lat, lon = _validate_coords(latitude, longitude)
        with self.connect() as con:
            loc = con.execute(
                "SELECT id, name FROM locations WHERE id = ?", (location_id,)
            ).fetchone()
            if loc is None:
                raise NotFoundError(f"Location {location_id} not found.")
            try:
                doc_id = con.insert_returning_id(
                    "INSERT INTO doctors (name, location_id, latitude, longitude) VALUES (?, ?, ?, ?)",
                    (cleaned, location_id, lat, lon),
                )
            except _INTEGRITY_ERRORS as exc:
                raise ConflictError(f"Doctor '{cleaned}' already exists.") from exc
        return {
            "id": doc_id,
            "code": format_code("DOC", doc_id),
            "name": cleaned,
            "location_id": location_id,
            "location_name": loc["name"],
            "latitude": lat,
            "longitude": lon,
        }

    def delete_doctor(self, doctor_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM doctors WHERE id = ?", (doctor_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Doctor {doctor_id} not found.")
        except _INTEGRITY_ERRORS as exc:
            raise ConflictError(
                "Cannot delete doctor because they have transactions or requirements."
            ) from exc

    # --- Representatives ---

    def list_representatives(self) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT r.id, r.name, r.location_id, l.name AS location_name, u.email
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
                "email": r["email"],
            }
            for r in rows
        ]

    def get_representative(self, rep_id: int) -> dict[str, Any]:
        with self.connect() as con:
            row = con.execute(
                """
                SELECT r.id, r.name, r.location_id, l.name AS location_name, u.email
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
            "email": row["email"],
        }

    def create_representative(
        self,
        name: str,
        location_id: int,
        email: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        cleaned = _clean_name(name, "Representative name")
        cleaned_email: str | None = None
        if email or password:
            if not email or not password:
                raise ValidationError(
                    "Both email and password are required to create a rep login."
                )
            cleaned_email = _clean_email(email, "Email")
            _validate_password(password)

        with self.connect() as con:
            loc = con.execute(
                "SELECT id, name FROM locations WHERE id = ?", (location_id,)
            ).fetchone()
            if loc is None:
                raise NotFoundError(f"Location {location_id} not found.")
            try:
                rep_id = con.insert_returning_id(
                    "INSERT INTO representatives (name, location_id) VALUES (?, ?)",
                    (cleaned, location_id),
                )
                if cleaned_email and password:
                    con.execute(
                        """
                        INSERT INTO users (email, password_hash, role, rep_id, created_at)
                        VALUES (?, ?, 'rep', ?, ?)
                        """,
                        (cleaned_email, hash_password(password), rep_id, _utc_iso()),
                    )
            except _INTEGRITY_ERRORS as exc:
                raise ConflictError(
                    f"Representative '{cleaned}' or email already exists."
                ) from exc
        return {
            "id": rep_id,
            "code": format_code("REP", rep_id),
            "name": cleaned,
            "location_id": location_id,
            "location_name": loc["name"],
            "email": cleaned_email,
        }

    def delete_representative(self, rep_id: int) -> None:
        try:
            with self.connect() as con:
                cur = con.execute("DELETE FROM representatives WHERE id = ?", (rep_id,))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Representative {rep_id} not found.")
        except _INTEGRITY_ERRORS as exc:
            raise ConflictError(
                "Cannot delete representative because they have transactions, requirements, or claims."
            ) from exc

    # --- Shared helpers for Transactions & Requirements ---

    def _validate_assignment(
        self,
        con: _CompatConnection,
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
            record_id = con.insert_returning_id(
                f"""
                INSERT INTO {table}
                    (rep_id, doctor_id, medicine_id, sample_count, location_id, {date_column})
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (rep_id, doctor_id, medicine_id, sample_count, loc_id, iso_date),
            )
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

    def create_transactions_batch(
        self,
        rep_id: int,
        doctor_id: int,
        delivery_date: str | date,
        items: Sequence[tuple[int, int]],
    ) -> list[dict[str, Any]]:
        """Atomically record one or more medicines delivered during a single doctor visit."""
        if not items:
            raise ValidationError("At least one medicine must be specified.")
        iso_date = _validate_iso_date(delivery_date)
        seen_meds: set[int] = set()
        for med_id, count in items:
            if count < 0:
                raise ValidationError("Sample count cannot be negative.")
            if med_id in seen_meds:
                raise ValidationError("Duplicate medicine selected in the same visit.")
            seen_meds.add(med_id)

        created: list[dict[str, Any]] = []
        with self.connect(immediate=True) as con:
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

            if rep["location_id"] != doc["location_id"]:
                raise ValidationError("Representative and Doctor must belong to the same location.")

            loc_id = int(rep["location_id"])
            loc_name = str(rep["location_name"])

            validated_meds: list[tuple[dict[str, Any], int]] = []
            for med_id, count in items:
                med = con.execute(
                    "SELECT id, name FROM medicines WHERE id = ?",
                    (med_id,),
                ).fetchone()
                if med is None:
                    raise NotFoundError(f"Medicine {med_id} not found.")
                validated_meds.append((dict(med), count))

            for med, count in validated_meds:
                record_id = con.insert_returning_id(
                    """
                    INSERT INTO transactions
                        (rep_id, doctor_id, medicine_id, sample_count, location_id, delivery_date)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (rep_id, doctor_id, med["id"], count, loc_id, iso_date),
                )
                created.append(
                    {
                        "id": record_id,
                        "code": format_code("TRA", record_id),
                        "rep_id": rep_id,
                        "rep_name": rep["name"],
                        "doctor_id": doctor_id,
                        "doctor_name": doc["name"],
                        "medicine_id": med["id"],
                        "medicine_name": med["name"],
                        "sample_count": count,
                        "location_id": loc_id,
                        "location_name": loc_name,
                        "date": iso_date,
                    }
                )
        return created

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

        latest_by_req: dict[int, Any] = {}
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

    def _check_requirement_conflict(
        self,
        con: _CompatConnection,
        rep_id: int,
        rep_name: str,
        doctor_id: int,
        doc_name: str,
        medicine_id: int,
        med_name: str,
        iso_date: str,
    ) -> None:
        existing = con.execute(
            """
            SELECT req.id, u.email AS assigned_by
            FROM requirements req
            LEFT JOIN users u ON req.created_by = u.id
            WHERE req.rep_id = ? AND req.doctor_id = ? AND req.medicine_id = ? AND req.required_date = ?
            LIMIT 1
            """,
            (rep_id, doctor_id, medicine_id, iso_date),
        ).fetchone()
        if existing is not None:
            by_note = (
                f" (assigned by {existing['assigned_by']})" if existing["assigned_by"] else ""
            )
            raise ConflictError(
                f"Conflict: Representative {rep_name} has already been given this requirement "
                f"(Dr. {doc_name}, {med_name} on {iso_date}){by_note}."
            )

    def create_requirement(
        self,
        rep_id: int,
        doctor_id: int,
        medicine_id: int,
        sample_count: int,
        required_date: str | date,
        created_by: int | None = None,
    ) -> dict[str, Any]:
        return self.create_requirements_batch(
            rep_id=rep_id,
            doctor_id=doctor_id,
            required_date=required_date,
            items=[(medicine_id, sample_count)],
            created_by=created_by,
        )[0]

    def create_requirements_batch(
        self,
        rep_id: int,
        doctor_id: int,
        required_date: str | date,
        items: Sequence[tuple[int, int]],
        created_by: int | None = None,
    ) -> list[dict[str, Any]]:
        """Atomically assign one or more medicines for a rep's doctor visit on a given date."""
        if not items:
            raise ValidationError("At least one medicine must be specified.")
        iso_date = _validate_iso_date(required_date)
        seen_meds: set[int] = set()
        for med_id, count in items:
            if count < 0:
                raise ValidationError("Sample count cannot be negative.")
            if med_id in seen_meds:
                raise ValidationError("Duplicate medicine selected in the same visit.")
            seen_meds.add(med_id)

        created: list[dict[str, Any]] = []
        with self.connect(immediate=True) as con:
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

            if rep["location_id"] != doc["location_id"]:
                raise ValidationError("Representative and Doctor must belong to the same location.")

            loc_id = int(rep["location_id"])
            loc_name = str(rep["location_name"])

            validated_meds: list[tuple[dict[str, Any], int]] = []
            for med_id, count in items:
                med = con.execute(
                    "SELECT id, name FROM medicines WHERE id = ?",
                    (med_id,),
                ).fetchone()
                if med is None:
                    raise NotFoundError(f"Medicine {med_id} not found.")
                self._check_requirement_conflict(
                    con,
                    rep_id,
                    rep["name"],
                    doctor_id,
                    doc["name"],
                    med_id,
                    med["name"],
                    iso_date,
                )
                validated_meds.append((dict(med), count))

            for med, count in validated_meds:
                try:
                    record_id = con.insert_returning_id(
                        """
                        INSERT INTO requirements
                            (rep_id, doctor_id, medicine_id, sample_count, location_id, required_date, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (rep_id, doctor_id, med["id"], count, loc_id, iso_date, created_by),
                    )
                except _INTEGRITY_ERRORS as exc:
                    raise ConflictError(
                        f"Conflict: Representative {rep['name']} has already been given this requirement "
                        f"(Dr. {doc['name']}, {med['name']} on {iso_date})."
                    ) from exc
                created.append(
                    {
                        "id": record_id,
                        "code": format_code("REQ", record_id),
                        "rep_id": rep_id,
                        "rep_name": rep["name"],
                        "doctor_id": doctor_id,
                        "doctor_name": doc["name"],
                        "medicine_id": med["id"],
                        "medicine_name": med["name"],
                        "sample_count": count,
                        "location_id": loc_id,
                        "location_name": loc_name,
                        "date": iso_date,
                    }
                )
        return created

    def delete_requirement(self, requirement_id: int) -> list[str]:
        with self.connect(immediate=True) as con:
            req_row = con.execute(
                f"SELECT id FROM requirements WHERE id = ?{con.for_update()}",
                (requirement_id,),
            ).fetchone()
            if req_row is None:
                raise NotFoundError(f"Requirement {requirement_id} not found.")
            proof_rows = con.execute(
                "SELECT DISTINCT proof_filename FROM claims WHERE requirement_id = ?",
                (requirement_id,),
            ).fetchall()
            con.execute("DELETE FROM requirements WHERE id = ?", (requirement_id,))
            # Only return proof files no longer referenced by any other claim (shared visit proofs)
            removable: list[str] = []
            for row in sorted(proof_rows, key=lambda r: r["proof_filename"]):
                fname = row["proof_filename"]
                if con.is_postgres:
                    con.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (fname,))
                still_used = con.execute(
                    "SELECT 1 FROM claims WHERE proof_filename = ? LIMIT 1",
                    (fname,),
                ).fetchone()
                if still_used is None:
                    removable.append(fname)
        return removable

    # --- Claims & Verification ---

    def _serialize_claim(self, row: Any) -> dict[str, Any]:
        raw_verified = row["location_verified"]
        location_verified = None if raw_verified is None else bool(raw_verified)
        if location_verified is True:
            location_status = "verified"
        elif location_verified is False:
            location_status = "out_of_range"
        else:
            location_status = "unverified"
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
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "location_accuracy_m": row["location_accuracy_m"],
            "distance_km": row["distance_km"],
            "location_verified": location_verified,
            "location_status": location_status,
            "status": row["status"],
            "review_notes": row["review_notes"],
            "reviewed_by_email": row["reviewed_by_email"],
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
            c.latitude,
            c.longitude,
            c.location_accuracy_m,
            c.distance_km,
            c.location_verified,
            c.status,
            c.review_notes,
            reviewer.email AS reviewed_by_email,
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
        latitude: float | None = None,
        longitude: float | None = None,
        location_accuracy_m: float | None = None,
    ) -> dict[str, Any]:
        return self.create_claims_batch(
            items=[(requirement_id, sample_count)],
            rep_id=rep_id,
            delivery_date=delivery_date,
            notes=notes,
            proof_filename=proof_filename,
            proof_original_name=proof_original_name,
            proof_content_type=proof_content_type,
            latitude=latitude,
            longitude=longitude,
            location_accuracy_m=location_accuracy_m,
        )[0]

    def create_claims_batch(
        self,
        items: Sequence[tuple[int, int]],
        rep_id: int,
        delivery_date: str | date,
        notes: str,
        proof_filename: str,
        proof_original_name: str,
        proof_content_type: str,
        latitude: float | None = None,
        longitude: float | None = None,
        location_accuracy_m: float | None = None,
    ) -> list[dict[str, Any]]:
        """Atomically submit proof + GPS for multiple medicine requirements in a single doctor visit."""
        if not items:
            raise ValidationError("At least one requirement must be specified.")
        iso_date = _validate_iso_date(delivery_date)
        lat, lon = _validate_coords(latitude, longitude)
        if location_accuracy_m is not None and (
            not math.isfinite(location_accuracy_m) or location_accuracy_m < 0
        ):
            raise ValidationError("Location accuracy must be a non-negative finite number.")
        cleaned_notes = notes.strip()
        if len(cleaned_notes) > 500:
            raise ValidationError("Notes cannot exceed 500 characters.")

        seen_reqs: set[int] = set()
        for req_id, count in items:
            if count < 0:
                raise ValidationError("Sample count cannot be negative.")
            if req_id in seen_reqs:
                raise ValidationError("Duplicate requirement in visit submission.")
            seen_reqs.add(req_id)

        # Lock requirements in deterministic sorted ID order to prevent PostgreSQL deadlocks
        ordered_items = sorted(items, key=lambda pair: pair[0])

        created_claims: list[dict[str, Any]] = []
        with self.connect(immediate=True) as con:
            visit_doctor_id: int | None = None
            prepared: list[tuple[int, int, float | None, bool | int | None]] = []

            for req_id, count in ordered_items:
                req = con.execute(
                    f"""
                    SELECT
                        req.id, req.rep_id, req.doctor_id,
                        d.latitude AS doc_lat, d.longitude AS doc_lon,
                        l.latitude AS loc_lat, l.longitude AS loc_lon, l.radius_km AS loc_radius_km
                    FROM requirements req
                    JOIN doctors d ON req.doctor_id = d.id
                    JOIN locations l ON req.location_id = l.id
                    WHERE req.id = ?{con.for_update("req")}
                    """,
                    (req_id,),
                ).fetchone()
                if req is None:
                    raise NotFoundError(f"Requirement {req_id} not found.")
                if int(req["rep_id"]) != rep_id:
                    raise ValidationError(
                        "You can only submit claims for your own assigned requirements."
                    )
                if visit_doctor_id is None:
                    visit_doctor_id = int(req["doctor_id"])
                elif int(req["doctor_id"]) != visit_doctor_id:
                    raise ValidationError(
                        "All medicines in a single visit submission must be for the same doctor."
                    )

                existing = con.execute(
                    """
                    SELECT id, status FROM claims
                    WHERE requirement_id = ? AND status IN ('pending', 'approved')
                    LIMIT 1
                    """,
                    (req_id,),
                ).fetchone()
                if existing is not None:
                    raise ConflictError(f"Requirement already has a {existing['status']} claim.")

                distance_km: float | None = None
                location_verified: bool | int | None = None
                if lat is not None and lon is not None:
                    accuracy_buffer_km = min(
                        (location_accuracy_m or 0.0) / 1000.0,
                        MAX_ACCURACY_BUFFER_KM,
                    )
                    if req["doc_lat"] is not None and req["doc_lon"] is not None:
                        distance_km = round(
                            haversine_km(lat, lon, req["doc_lat"], req["doc_lon"]), 3
                        )
                        allowed_km = CLINIC_RADIUS_KM + accuracy_buffer_km
                        is_ok = distance_km <= allowed_km
                        location_verified = is_ok if con.is_postgres else (1 if is_ok else 0)
                    elif req["loc_lat"] is not None and req["loc_lon"] is not None:
                        distance_km = round(
                            haversine_km(lat, lon, req["loc_lat"], req["loc_lon"]), 3
                        )
                        allowed_km = float(req["loc_radius_km"] or 25.0) + accuracy_buffer_km
                        is_ok = distance_km <= allowed_km
                        location_verified = is_ok if con.is_postgres else (1 if is_ok else 0)
                prepared.append((req_id, count, distance_km, location_verified))

            now_iso = _utc_iso()
            for req_id, count, distance_km, location_verified in prepared:
                try:
                    claim_id = con.insert_returning_id(
                        """
                        INSERT INTO claims (
                            requirement_id, rep_id, sample_count, delivery_date, notes,
                            proof_filename, proof_original_name, proof_content_type,
                            latitude, longitude, location_accuracy_m, distance_km, location_verified,
                            status, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                        """,
                        (
                            req_id,
                            rep_id,
                            count,
                            iso_date,
                            cleaned_notes,
                            proof_filename,
                            proof_original_name,
                            proof_content_type,
                            lat,
                            lon,
                            float(location_accuracy_m) if location_accuracy_m is not None else None,
                            distance_km,
                            location_verified,
                            now_iso,
                        ),
                    )
                except _INTEGRITY_ERRORS as exc:
                    raise ConflictError("Requirement already has an active claim.") from exc
                row = con.execute(
                    self._CLAIM_SELECT_SQL + " WHERE c.id = ?", (claim_id,)
                ).fetchone()
                created_claims.append(self._serialize_claim(row))
        return created_claims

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

        with self.connect(immediate=True) as con:
            claim = con.execute(
                f"""
                SELECT
                    c.id, c.status, c.rep_id, c.sample_count, c.delivery_date,
                    req.doctor_id, req.medicine_id, req.location_id
                FROM claims c
                JOIN requirements req ON c.requirement_id = req.id
                WHERE c.id = ?{con.for_update("c")}
                """,
                (claim_id,),
            ).fetchone()
            if claim is None:
                raise NotFoundError(f"Claim {claim_id} not found.")
            if claim["status"] != "pending":
                raise ConflictError(f"Claim has already been {claim['status']}.")

            transaction_id: int | None = None
            if decision == "approved":
                transaction_id = con.insert_returning_id(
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

            update_cur = con.execute(
                """
                UPDATE claims
                SET status = ?, review_notes = ?, reviewed_by = ?, reviewed_at = ?, transaction_id = ?
                WHERE id = ? AND status = 'pending'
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
            if update_cur.rowcount != 1:
                raise ConflictError("Claim has already been reviewed.")
            updated = con.execute(
                self._CLAIM_SELECT_SQL + " WHERE c.id = ?", (claim_id,)
            ).fetchone()
        return self._serialize_claim(updated)

    # --- Bug Reports ---

    @staticmethod
    def _serialize_bug_report(row: Any) -> dict[str, Any]:
        has_attachment = bool(row["attachment_filename"])
        return {
            "id": row["id"],
            "code": format_code("BUG", row["id"]),
            "user_id": row["user_id"],
            "reporter_email": row["reporter_email"],
            "reporter_role": row["reporter_role"],
            "device_info": row["device_info"],
            "surface": row["surface"],
            "description": row["description"],
            "attachment_filename": row["attachment_filename"],
            "attachment_original_name": row["attachment_original_name"],
            "attachment_content_type": row["attachment_content_type"],
            "attachment_url": f"/api/bug-reports/{row['id']}/attachment"
            if has_attachment
            else None,
            "status": row["status"],
            "created_at": row["created_at"],
        }

    def create_bug_report(
        self,
        user_id: int | None,
        reporter_email: str,
        reporter_role: str,
        device_info: str,
        surface: str,
        description: str,
        attachment_filename: str | None = None,
        attachment_original_name: str | None = None,
        attachment_content_type: str | None = None,
    ) -> dict[str, Any]:
        cleaned_device = _clean_name(device_info, "Device information")[:250]
        cleaned_desc = _clean_name(description, "Issue description")
        if len(cleaned_desc) > 2000:
            raise ValidationError("Issue description cannot exceed 2000 characters.")
        if surface not in ("app", "website"):
            raise ValidationError("Surface must be 'app' or 'website'.")

        with self.connect() as con:
            bug_id = con.insert_returning_id(
                """
                INSERT INTO bug_reports (
                    user_id, reporter_email, reporter_role, device_info, surface,
                    description, attachment_filename, attachment_original_name,
                    attachment_content_type, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (
                    user_id,
                    reporter_email,
                    reporter_role,
                    cleaned_device,
                    surface,
                    cleaned_desc,
                    attachment_filename,
                    attachment_original_name,
                    attachment_content_type,
                    _utc_iso(),
                ),
            )
            row = con.execute("SELECT * FROM bug_reports WHERE id = ?", (bug_id,)).fetchone()
        return self._serialize_bug_report(row)

    def get_bug_report(self, bug_id: int) -> dict[str, Any]:
        with self.connect() as con:
            row = con.execute("SELECT * FROM bug_reports WHERE id = ?", (bug_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"Bug report {bug_id} not found.")
        return self._serialize_bug_report(row)

    def list_bug_reports(self, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM bug_reports"
        params: tuple[Any, ...] = ()
        if status is not None:
            if status not in ("open", "in_progress", "resolved"):
                raise ValidationError("Status must be 'open', 'in_progress', or 'resolved'.")
            query += " WHERE status = ?"
            params = (status,)
        query += (
            " ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END, id DESC"
        )
        with self.connect() as con:
            rows = con.execute(query, params).fetchall()
        return [self._serialize_bug_report(r) for r in rows]

    def update_bug_report_status(self, bug_id: int, status: str) -> dict[str, Any]:
        if status not in ("open", "in_progress", "resolved"):
            raise ValidationError("Status must be 'open', 'in_progress', or 'resolved'.")
        with self.connect() as con:
            cur = con.execute(
                "UPDATE bug_reports SET status = ? WHERE id = ?",
                (status, bug_id),
            )
            if cur.rowcount == 0:
                raise NotFoundError(f"Bug report {bug_id} not found.")
            row = con.execute("SELECT * FROM bug_reports WHERE id = ?", (bug_id,)).fetchone()
        return self._serialize_bug_report(row)

    # --- Uploaded File Storage (used when UPLOAD_STORAGE=db) ---

    def save_uploaded_file(self, filename: str, content_type: str, data: bytes) -> None:
        with self.connect() as con:
            con.execute(
                """
                INSERT INTO uploaded_files (filename, content_type, data, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (filename) DO UPDATE SET
                    content_type = EXCLUDED.content_type,
                    data = EXCLUDED.data,
                    created_at = EXCLUDED.created_at
                """,
                (filename, content_type, data, _utc_iso()),
            )

    def get_uploaded_file(self, filename: str) -> tuple[bytes, str] | None:
        with self.connect() as con:
            row = con.execute(
                "SELECT data, content_type FROM uploaded_files WHERE filename = ?",
                (filename,),
            ).fetchone()
        if row is None:
            return None
        return bytes(row["data"]), row["content_type"]

    def delete_uploaded_file(self, filename: str) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM uploaded_files WHERE filename = ?", (filename,))
