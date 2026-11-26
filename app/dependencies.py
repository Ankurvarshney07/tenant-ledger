"""
dependencies.py — FastAPI dependencies for auth, firm scoping, rate limiting, and isolation.
"""
from __future__ import annotations

import sqlite3

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader

from app.database import get_conn
from app.models import ApiKey, ApiKeyRole, Client, Firm
from app.auth import validate_api_key, require_roles
from app.rate_limit import check_firm_rate_limit

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_db() -> sqlite3.Connection:
    """FastAPI dependency returning a DB connection."""
    return get_conn()


def get_current_key(
    raw_key: str = Security(API_KEY_HEADER),
    conn: sqlite3.Connection = Depends(get_db),
) -> ApiKey:
    return validate_api_key(conn, raw_key)


def get_current_firm(
    api_key: ApiKey = Depends(get_current_key),
    conn: sqlite3.Connection = Depends(get_db),
) -> Firm:
    row = conn.execute(
        "SELECT * FROM firms WHERE id=? AND is_active=1", (api_key.firm_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Firm not active")
    check_firm_rate_limit(api_key.firm_id)
    return Firm.from_row(row)


def get_client_scoped(
    client_id: str,
    firm: Firm = Depends(get_current_firm),
    conn: sqlite3.Connection = Depends(get_db),
) -> Client:
    """Fetch a client enforcing firm-level isolation (404 on missing or cross-firm)."""
    row = conn.execute(
        "SELECT * FROM clients WHERE id=? AND firm_id=?", (client_id, firm.id)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return Client.from_row(row)


def admin_only(api_key: ApiKey = Depends(get_current_key)) -> ApiKey:
    return require_roles(ApiKeyRole.ADMIN)(api_key)


def advisor_or_admin(api_key: ApiKey = Depends(get_current_key)) -> ApiKey:
    return require_roles(ApiKeyRole.ADMIN, ApiKeyRole.ADVISOR)(api_key)


def any_role(api_key: ApiKey = Depends(get_current_key)) -> ApiKey:
    return api_key
