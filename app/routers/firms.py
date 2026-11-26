"""
routers/firms.py — Firm and API-key management.
"""
from __future__ import annotations

import sqlite3
import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.auth import generate_raw_key, hash_key
from app.dependencies import admin_only, get_db
from app.models import ApiKey, ApiKeyRole
from app.schemas import ApiKeyCreate, ApiKeyCreated, FirmCreate, FirmCreated, FirmRead
from app.services import write_audit

router = APIRouter(prefix="/v1/firms", tags=["firms"])


@router.post("", response_model=FirmCreated, status_code=201)
def create_firm(
    body: FirmCreate,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Create a new advisory firm and issue its bootstrap ADMIN API key (shown once)."""
    firm_id = str(uuid.uuid4())
    key_id = str(uuid.uuid4())
    raw_key = generate_raw_key()

    conn.execute("INSERT INTO firms (id, name) VALUES (?, ?)", (firm_id, body.name))
    conn.execute(
        "INSERT INTO api_keys (id, firm_id, key_hash, role, label) VALUES (?, ?, ?, ?, ?)",
        (key_id, firm_id, hash_key(raw_key), ApiKeyRole.ADMIN.value, "bootstrap-admin"),
    )
    write_audit(
        conn,
        firm_id=firm_id,
        actor_key_id=key_id,
        action="CREATE_FIRM",
        entity_type="firm",
        entity_id=firm_id,
        meta={"name": body.name},
    )
    conn.commit()
    row = conn.execute("SELECT * FROM firms WHERE id=?", (firm_id,)).fetchone()
    return FirmCreated(
        id=row["id"],
        name=row["name"],
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
        admin_api_key=raw_key,
    )


@router.get("/{firm_id}", response_model=FirmRead)
def get_firm(
    firm_id: str,
    conn: sqlite3.Connection = Depends(get_db),
    actor: ApiKey = Depends(admin_only),
):
    if actor.firm_id != firm_id:
        raise HTTPException(status_code=403, detail="Not authorized for this firm")
    row = conn.execute("SELECT * FROM firms WHERE id=?", (firm_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Firm not found")
    return FirmRead(
        id=row["id"],
        name=row["name"],
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
    )


@router.post("/{firm_id}/api-keys", response_model=ApiKeyCreated, status_code=201)
def create_api_key(
    firm_id: str,
    body: ApiKeyCreate,
    conn: sqlite3.Connection = Depends(get_db),
    actor: ApiKey = Depends(admin_only),
):
    """Generate a new API key for a firm. Raw key shown ONCE — not stored."""
    if actor.firm_id != firm_id:
        raise HTTPException(status_code=403, detail="Not authorized for this firm")

    raw = generate_raw_key()
    key_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO api_keys (id, firm_id, key_hash, role, label) VALUES (?, ?, ?, ?, ?)",
        (key_id, firm_id, hash_key(raw), body.role.value, body.label),
    )
    write_audit(
        conn,
        firm_id=firm_id,
        actor_key_id=actor.id,
        action="CREATE_API_KEY",
        entity_type="api_key",
        entity_id=key_id,
        meta={"role": body.role.value, "label": body.label},
    )
    conn.commit()
    row = conn.execute("SELECT * FROM api_keys WHERE id=?", (key_id,)).fetchone()
    return ApiKeyCreated(
        id=row["id"],
        raw_key=raw,
        role=ApiKeyRole(row["role"]),
        label=row["label"],
        created_at=row["created_at"],
    )
