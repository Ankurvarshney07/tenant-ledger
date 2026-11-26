"""
routers/audit.py — Compliance audit log (ADMIN only).
"""
import sqlite3
from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from app.dependencies import admin_only, get_current_firm, get_db
from app.models import ApiKey, AuditLog, Firm
from app.schemas import AuditLogRead

router = APIRouter(prefix="/v1/audit", tags=["audit"])


@router.get("", response_model=List[AuditLogRead])
def get_audit_log(
    conn: sqlite3.Connection = Depends(get_db),
    firm: Firm = Depends(get_current_firm),
    _actor: ApiKey = Depends(admin_only),
    entity_type: Optional[str] = Query(None),
    entity_id: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """Compliance audit trail — read-only, ADMIN only, scoped to firm."""
    where = ["firm_id=?"]
    params: list = [firm.id]

    if entity_type:
        where.append("entity_type=?"); params.append(entity_type)
    if entity_id:
        where.append("entity_id=?"); params.append(entity_id)
    if action:
        where.append("action=?"); params.append(action)

    where_sql = " AND ".join(where)
    rows = conn.execute(
        f"SELECT * FROM audit_logs WHERE {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()

    return [
        AuditLogRead(
            id=r["id"], firm_id=r["firm_id"], actor_key_id=r["actor_key_id"],
            action=r["action"], entity_type=r["entity_type"], entity_id=r["entity_id"],
            meta=r["meta"], created_at=r["created_at"],
        )
        for r in rows
    ]
