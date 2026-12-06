"""Cryptographic utilities with post-quantum-safe symmetric/hashing parameters.

Grover's algorithm reduces brute-force security of symmetric primitives by half,
so all secrets, salts, hashes, and derived keys use >= 256-bit security margins
(>= 128-bit post-quantum security).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

# OWASP-aligned memory-hard scrypt parameters with 256-bit salt & 512-bit derived key
SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024  # 64 MiB
SALT_BYTES = 32
KEY_LEN = 64

# 256-bit CSPRNG session token (128-bit post-quantum entropy)
SESSION_TOKEN_BYTES = 32


def hash_password(password: str) -> str:
    """Hash a plaintext password with a 256-bit salt using scrypt."""
    salt = secrets.token_bytes(SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=KEY_LEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time.

    Supports both the current parameterized format (scrypt$N$r$p$salt$hash)
    and legacy format (scrypt$salt$hash) for seamless upgrades.
    """
    parts = stored_hash.split("$")
    if parts[0] != "scrypt":
        return False

    try:
        if len(parts) == 6:
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt = bytes.fromhex(parts[4])
            expected = bytes.fromhex(parts[5])
        elif len(parts) == 3:
            # Legacy v1 format
            n, r, p = 16384, 8, 1
            salt = bytes.fromhex(parts[1])
            expected = bytes.fromhex(parts[2])
        else:
            return False
    except ValueError:
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=SCRYPT_MAXMEM,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def generate_session_token() -> str:
    """Generate a 256-bit cryptographically secure URL-safe session token."""
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """Hash a session token with SHA3-256 before database storage."""
    return hashlib.sha3_256(token.encode("utf-8")).hexdigest()


def verify_file_signature(data: bytes, content_type: str) -> bool:
    """Verify that uploaded file bytes match the declared MIME magic signature."""
    if content_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if content_type == "application/pdf":
        return data.startswith(b"%PDF-")
    if content_type == "video/mp4":
        return len(data) >= 12 and data[4:8] == b"ftyp"
    if content_type == "video/quicktime":
        return len(data) >= 12 and data[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free")
    if content_type == "video/webm":
        return data.startswith(b"\x1a\x45\xdf\xa3")
    return False
