"""
auth.py — API key hashing, validation, and role enforcement.
"""
import hashlib
import secrets

from fastapi import HTTPException, status

from app.models import ApiKey, ApiKeyRole


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def generate_raw_key() -> str:
    return secrets.token_hex(32)


def validate_api_key(conn, raw_key: str) -> ApiKey:
    """Look up and return the ApiKey for a raw key. Raises 401 if invalid/revoked."""
    if not raw_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-API-Key header")
    kh = hash_key(raw_key)
    row = conn.execute(
        "SELECT * FROM api_keys WHERE key_hash=? AND revoked_at IS NULL", (kh,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked API key")
    return ApiKey.from_row(row)


def require_roles(*roles: ApiKeyRole):
    """Returns a callable that enforces the given roles on an ApiKey."""
    def _check(api_key: ApiKey) -> ApiKey:
        if api_key.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {api_key.role} is not permitted for this action",
            )
        return api_key
    return _check
