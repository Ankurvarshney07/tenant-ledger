"""
routers/clients.py — Client registration and balance queries.
"""
import sqlite3
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, HTTPException

from app.dependencies import advisor_or_admin, any_role, get_current_firm, get_client_scoped, get_db
from app.models import ApiKey, Client, Firm
from app.schemas import ClientBalance, ClientCreate, ClientRead
from app.services import compute_balance, get_all_currencies, write_audit

router = APIRouter(prefix="/v1/clients", tags=["clients"])


@router.post("", response_model=ClientRead, status_code=201)
def register_client(
    body: ClientCreate,
    conn: sqlite3.Connection = Depends(get_db),
    firm: Firm = Depends(get_current_firm),
    actor: ApiKey = Depends(advisor_or_admin),
):
    """Register (or retrieve) a client by external ref. Idempotent."""
    row = conn.execute(
        "SELECT * FROM clients WHERE firm_id=? AND external_ref=?",
        (firm.id, body.external_ref),
    ).fetchone()
    if row:
        return ClientRead(id=row["id"], firm_id=row["firm_id"],
                          external_ref=row["external_ref"], created_at=row["created_at"])

    client_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO clients (id, firm_id, external_ref) VALUES (?, ?, ?)",
        (client_id, firm.id, body.external_ref),
    )
    write_audit(conn, firm_id=firm.id, actor_key_id=actor.id,
                action="CREATE_CLIENT", entity_type="client", entity_id=client_id,
                meta={"external_ref": body.external_ref})
    conn.commit()
    row = conn.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone()
    return ClientRead(id=row["id"], firm_id=row["firm_id"],
                      external_ref=row["external_ref"], created_at=row["created_at"])


@router.get("/{client_id}", response_model=ClientRead)
def get_client(
    client: Client = Depends(get_client_scoped),
    _: ApiKey = Depends(any_role),
):
    return ClientRead(id=client.id, firm_id=client.firm_id,
                      external_ref=client.external_ref, created_at=client.created_at)


@router.get("/{client_id}/balance", response_model=List[ClientBalance])
def get_balance(
    client: Client = Depends(get_client_scoped),
    firm: Firm = Depends(get_current_firm),
    as_of: Optional[str] = Query(None, description="Point-in-time date YYYY-MM-DD"),
    conn: sqlite3.Connection = Depends(get_db),
    _: ApiKey = Depends(any_role),  # SUPPORT role can read balances
):
    """Return current (or point-in-time) balance per currency. All roles allowed."""
    currencies = get_all_currencies(conn, firm.id, client.id)
    if not currencies:
        return []

    result = []
    for cur in currencies:
        bal = compute_balance(conn, firm_id=firm.id, client_id=client.id,
                              currency=cur, as_of=as_of)
        result.append(ClientBalance(
            client_id=client.id, external_ref=client.external_ref,
            currency=cur, balance=bal, as_of=as_of,
        ))
    return result
