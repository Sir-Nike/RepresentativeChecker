"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    database_url: str
    upload_dir: Path
    upload_storage: str = "local"
    host: str = "0.0.0.0"
    port: int = 8000
    workers: int = 1
    db_pool_min: int = 2
    db_pool_max: int = 20
    admin_email: str = "shreenikethchess@gmail.com"
    admin_password: str = "Hello123!"
    session_ttl_hours: int = 24
    max_upload_bytes: int = 5 * 1024 * 1024
    secure_cookies: bool = False
    forwarded_allow_ips: str = "127.0.0.1"

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith(("postgresql://", "postgres://"))

    @classmethod
    def from_env(cls) -> Settings:
        raw_url = os.getenv("DATABASE_URL")
        if not raw_url:
            raw_url = os.getenv("DATABASE_PATH", "data/rep_checker.db")
        raw_upload = os.getenv("UPLOAD_DIR", "data/uploads")
        raw_storage = os.getenv("UPLOAD_STORAGE", "local").strip().lower()
        upload_storage = raw_storage if raw_storage in ("local", "db") else "local"
        host = os.getenv("HOST", "0.0.0.0")
        port = int(os.getenv("PORT", "8000"))
        workers = max(1, int(os.getenv("WORKERS", "1")))
        db_pool_min = max(1, int(os.getenv("DB_POOL_MIN", "2")))
        db_pool_max = max(db_pool_min, int(os.getenv("DB_POOL_MAX", "20")))
        admin_email = (
            os.getenv("ADMIN_EMAIL")
            or os.getenv("ADMIN_USERNAME")
            or "shreenikethchess@gmail.com"
        )
        if "@" not in admin_email:
            admin_email = f"{admin_email.strip()}@repchecker.local"
        admin_password = os.getenv("ADMIN_PASSWORD", "Hello123!")
        session_ttl_hours = int(os.getenv("SESSION_TTL_HOURS", "24"))
        secure_cookies = _env_bool("SECURE_COOKIES", default=False)
        forwarded_allow_ips = os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1").strip() or "127.0.0.1"
        return cls(
            database_url=raw_url,
            upload_dir=Path(raw_upload),
            upload_storage=upload_storage,
            host=host,
            port=port,
            workers=workers,
            db_pool_min=db_pool_min,
            db_pool_max=db_pool_max,
            admin_email=admin_email,
            admin_password=admin_password,
            session_ttl_hours=session_ttl_hours,
            secure_cookies=secure_cookies,
            forwarded_allow_ips=forwarded_allow_ips,
        )
