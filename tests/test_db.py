"""Tests for SQLite repository and domain validation."""

from __future__ import annotations

import pytest

from rep_checker.db import (
    AuthError,
    ConflictError,
    Database,
    NotFoundError,
    ValidationError,
    hash_password,
)


def test_crud_and_codes(tmp_path):
    db = Database(tmp_path / "test.db")

    loc = db.create_location("Downtown")
    assert loc["code"] == "LOC0001"
    assert loc["name"] == "Downtown"

    med = db.create_medicine("Amoxicillin")
    assert med["code"] == "MED0001"

    doc = db.create_doctor("Smith", loc["id"])
    assert doc["code"] == "DOC0001"
    assert doc["location_name"] == "Downtown"

    rep = db.create_representative("Alice", loc["id"])
    assert rep["code"] == "REP0001"

    req = db.create_requirement(rep["id"], doc["id"], med["id"], 10, "2026-05-01")
    assert req["code"] == "REQ0001"
    assert req["date"] == "2026-05-01"

    tra = db.create_transaction(rep["id"], doc["id"], med["id"], 10, "2026-05-01")
    assert tra["code"] == "TRA0001"

    # Foreign key restriction prevents deleting referenced location
    with pytest.raises(ConflictError):
        db.delete_location(loc["id"])

    db.delete_transaction(tra["id"])
    db.delete_requirement(req["id"])
    db.delete_doctor(doc["id"])
    db.delete_representative(rep["id"])
    db.delete_medicine(med["id"])
    db.delete_location(loc["id"])

    assert db.list_locations() == []


def test_validation_errors(tmp_path):
    db = Database(tmp_path / "test.db")

    with pytest.raises(ValidationError):
        db.create_location("   ")

    loc1 = db.create_location("North")
    loc2 = db.create_location("South")
    med = db.create_medicine("Ibuprofen")
    doc = db.create_doctor("Patel", loc1["id"])
    rep = db.create_representative("Bob", loc2["id"])

    with pytest.raises(ValidationError, match="same location"):
        db.create_transaction(rep["id"], doc["id"], med["id"], 5, "2026-05-01")

    rep_same = db.create_representative("Carol", loc1["id"])
    with pytest.raises(ValidationError, match="negative"):
        db.create_requirement(rep_same["id"], doc["id"], med["id"], -1, "2026-05-01")

    with pytest.raises(NotFoundError):
        db.delete_location(9999)


def test_postgres_adapter_and_config(monkeypatch, tmp_path):
    from rep_checker.config import Settings
    from rep_checker.db import PG_SCHEMA_STATEMENTS, _adapt_sql_for_postgres, _CompatConnection

    # Placeholder & percent escaping
    assert _adapt_sql_for_postgres("SELECT * FROM t WHERE a = ? AND b LIKE '100%'") == (
        "SELECT * FROM t WHERE a = %s AND b LIKE '100%%'"
    )

    # _CompatConnection FOR UPDATE and RETURNING id behavior on Postgres mode
    executed: list[tuple[str, tuple]] = []

    class FakeCursor:
        def fetchone(self):
            return {"id": 42}

    class FakeRawPG:
        def execute(self, sql, params=()):
            executed.append((sql, params))
            return FakeCursor()

    pg_con = _CompatConnection(FakeRawPG(), is_postgres=True)
    assert pg_con.for_update("req") == " FOR UPDATE OF req"
    assert pg_con.for_update() == " FOR UPDATE"
    new_id = pg_con.insert_returning_id("INSERT INTO locations (name) VALUES (?)", ("Mumbai",))
    assert new_id == 42
    assert executed[-1] == ("INSERT INTO locations (name) VALUES (%s) RETURNING id", ("Mumbai",))

    # PG schema statements include all required tables in valid FK order and partial unique index
    joined_pg = "\n".join(PG_SCHEMA_STATEMENTS)
    for table in (
        "locations",
        "doctors",
        "representatives",
        "medicines",
        "users",
        "requirements",
        "claims",
        "login_attempts",
        "bug_reports",
        "uploaded_files",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in joined_pg
    assert joined_pg.index("CREATE TABLE IF NOT EXISTS users") < joined_pg.index(
        "CREATE TABLE IF NOT EXISTS requirements"
    )
    assert "idx_claims_active_req" in joined_pg

    # Upgrading a legacy manager user promotes them to 'admin'
    upgrade_db = Database(tmp_path / "upgrade.db")
    upgrade_db.create_user("lead@repchecker.local", "Hello123!", "manager")
    upgrade_db.ensure_default_admin("lead@repchecker.local", "Hello123!")
    promoted = upgrade_db.authenticate_user("lead@repchecker.local", "Hello123!")
    assert promoted["role"] == "admin"
    upgrade_db.close()

    # Legacy SQLite DB with users.username='admin' and bug_reports.reporter_username migrates cleanly
    import sqlite3

    legacy_path = tmp_path / "legacy.db"
    raw = sqlite3.connect(legacy_path)
    raw.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            rep_id INTEGER UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE bug_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            reporter_username TEXT NOT NULL,
            reporter_role TEXT NOT NULL,
            device_info TEXT NOT NULL,
            surface TEXT NOT NULL,
            description TEXT NOT NULL,
            attachment_filename TEXT,
            attachment_original_name TEXT,
            attachment_content_type TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_users_lower_username ON users(lower(username));
        """
    )
    raw.execute(
        "INSERT INTO users (username, password_hash, role, rep_id, created_at) VALUES (?, ?, ?, NULL, ?)",
        ("admin", hash_password("UserCustomPw!1"), "admin", "2026-01-01T00:00:00Z"),
    )
    raw.commit()
    raw.close()
    migrated_db = Database(legacy_path)
    migrated_db.ensure_default_admin("shreenikethchess@gmail.com", "Hello123!")
    migrated_user = migrated_db.authenticate_user("shreenikethchess@gmail.com", "UserCustomPw!1")
    assert migrated_user["email"] == "shreenikethchess@gmail.com"
    with pytest.raises(AuthError):
        migrated_db.authenticate_user("shreenikethchess@gmail.com", "Hello123!")
    migrated_db.close()

    # Postgres legacy column rename path emits expected RENAME COLUMN DDL
    pg_sql_calls: list[str] = []

    class PgMigrateCursor:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class PgMigrateRaw:
        def execute(self, sql, params=()):
            pg_sql_calls.append(sql)
            if "information_schema.columns" in sql:
                _table, col = params
                return PgMigrateCursor({"?column?": 1} if col in ("username", "reporter_username") else None)
            return PgMigrateCursor(None)

    Database._ensure_pg_columns(_CompatConnection(PgMigrateRaw(), is_postgres=True))
    assert "ALTER TABLE users RENAME COLUMN username TO email" in pg_sql_calls
    assert (
        "ALTER TABLE bug_reports RENAME COLUMN reporter_username TO reporter_email" in pg_sql_calls
    )

    # Settings.from_env recognizes PostgreSQL URL and pool/worker settings
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db:5432/repchecker")
    monkeypatch.setenv("WORKERS", "4")
    monkeypatch.setenv("DB_POOL_MIN", "3")
    monkeypatch.setenv("DB_POOL_MAX", "15")
    settings = Settings.from_env()
    assert settings.is_postgres is True
    assert settings.workers == 4
    assert settings.db_pool_min == 3
    assert settings.db_pool_max == 15

    # DB-backed login rate limiter persists across Database instances
    db_file = tmp_path / "ratelimit.db"
    db1 = Database(db_file)
    for _ in range(3):
        db1.record_login_failure("1.2.3.4:alice")
    db2 = Database(db_file)
    assert db2.check_login_rate_limit("1.2.3.4:alice", max_attempts=3) is True
    assert db2.check_login_rate_limit("1.2.3.4:bob", max_attempts=3) is False
    db2.clear_login_failures("1.2.3.4:alice")
    assert db2.check_login_rate_limit("1.2.3.4:alice", max_attempts=3) is False


def test_seed_demo_data_idempotent(tmp_path, monkeypatch):
    from rep_checker.db import Database
    from rep_checker.seed import seed_demo_data

    db_path = tmp_path / "seed_test.db"
    upload_dir = tmp_path / "seed_uploads"
    monkeypatch.setenv("DATABASE_URL", str(db_path))
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("ADMIN_EMAIL", "shreenikethchess@gmail.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "Hello123!")

    seed_demo_data()
    seed_demo_data()  # Re-running must skip cleanly without duplicating rows

    db = Database(db_path)
    try:
        assert len(db.list_locations()) == 6
        assert len(db.list_medicines()) == 8
        assert len(db.list_doctors()) == 9
        assert len(db.list_representatives()) == 6
        assert len(db.list_bug_reports()) == 2
        assert len(db.list_claims()) >= 5
    finally:
        db.close()


def test_admin_password_persists_across_restarts(tmp_path):
    """Redeploying or calling ensure_default_admin must never reset an existing admin's password."""
    db_path = tmp_path / "persist_pw.db"
    db = Database(db_path)
    db.ensure_default_admin("shreenikethchess@gmail.com", "Hello123!")
    admin = db.authenticate_user("shreenikethchess@gmail.com", "Hello123!")
    db.change_password(admin["id"], "Hello123!", "MyKeptPassword!99")
    db.close()

    # Simulate restarts / pushes with both the same and a different default ADMIN_PASSWORD
    restarted = Database(db_path)
    restarted.ensure_default_admin("shreenikethchess@gmail.com", "Hello123!")
    restarted.ensure_default_admin("shreenikethchess@gmail.com", "AnotherDefault!1")

    kept = restarted.authenticate_user("shreenikethchess@gmail.com", "MyKeptPassword!99")
    assert kept["email"] == "shreenikethchess@gmail.com"
    with pytest.raises(AuthError):
        restarted.authenticate_user("shreenikethchess@gmail.com", "Hello123!")
    with pytest.raises(AuthError):
        restarted.authenticate_user("shreenikethchess@gmail.com", "AnotherDefault!1")
    restarted.close()
