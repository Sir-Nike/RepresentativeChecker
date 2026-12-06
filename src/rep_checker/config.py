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
    database_path: Path
    upload_dir: Path
    host: str = "0.0.0.0"
    port: int = 8000
    admin_username: str = "admin"
    admin_password: str = "admin123"
    session_ttl_hours: int = 24
    max_upload_bytes: int = 5 * 1024 * 1024
    secure_cookies: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        raw_path = os.getenv("DATABASE_PATH", "data/rep_checker.db")
        raw_upload = os.getenv("UPLOAD_DIR", "data/uploads")
        host = os.getenv("HOST", "0.0.0.0")
        port = int(os.getenv("PORT", "8000"))
        admin_username = os.getenv("ADMIN_USERNAME", "admin")
        admin_password = os.getenv("ADMIN_PASSWORD", "admin123")
        session_ttl_hours = int(os.getenv("SESSION_TTL_HOURS", "24"))
        secure_cookies = _env_bool("SECURE_COOKIES", default=False)
        return cls(
            database_path=Path(raw_path),
            upload_dir=Path(raw_upload),
            host=host,
            port=port,
            admin_username=admin_username,
            admin_password=admin_password,
            session_ttl_hours=session_ttl_hours,
            secure_cookies=secure_cookies,
        )
