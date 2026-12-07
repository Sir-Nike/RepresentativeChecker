"""SQLite and PostgreSQL DDL schema definitions for RepresentativeChecker."""

from __future__ import annotations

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
CREATE INDEX IF NOT EXISTS idx_login_attempts_attempted_at ON login_attempts(attempted_at);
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
    "CREATE INDEX IF NOT EXISTS idx_login_attempts_attempted_at ON login_attempts(attempted_at)",
    "CREATE INDEX IF NOT EXISTS idx_users_lower_email ON users(lower(email))",
    "CREATE INDEX IF NOT EXISTS idx_bug_reports_status ON bug_reports(status)",
)
