"""
routers/transactions.py — Core transaction endpoints.
"""
from __future__ import annotations

import csv
import io
import sqlite3
import uuid
from datetime import date
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.dependencies import (
    advisor_or_admin, any_role, get_client_scoped, get_current_firm, get_db,
)
from app.models import ApiKey, Client, Firm, Transaction, TransactionType
from app.schemas import (
    BulkIngestRequest, BulkIngestResponse, BulkRowResult,
    LedgerPage, MonthlySummary, ReversalRequest,
    TransactionIn, TransactionRead,
)
from app.services import (
    compute_idempotency_key, compute_monthly_summary,
    evaluate_suspicious_flag, find_duplicate, get_or_create_client,
    invalidate_caches_for_txn, write_audit,
)

router = APIRouter(prefix="/v1", tags=["transactions"])

OUTFLOW_TYPES = {TransactionType.WITHDRAWAL, TransactionType.FEE, TransactionType.TRANSFER_OUT}


def _signed_amount(tx_type: TransactionType, amount: Decimal) -> Decimal:
    """Return signed amount: outflows negative, inflows positive."""
    if tx_type in OUTFLOW_TYPES:
        return -amount
    return amount


def _insert_transaction(
    conn: sqlite3.Connection,
    *,
    firm_id: str,
    client_id: str,
    tx_type: TransactionType,
    amount: Decimal,
    currency: str,
    txn_date,
    external_ref: Optional[str],
    ikey: str,
    reversal_of: Optional[str] = None,
    note: Optional[str] = None,
    is_flagged: bool = False,
    flag_reason: Optional[str] = None,
    created_by: Optional[str] = None,
) -> Transaction:
    tx_id = str(uuid.uuid4())
    signed = _signed_amount(tx_type, amount)
    conn.execute(
        """INSERT INTO transactions
           (id, firm_id, client_id, type, amount, currency, txn_date,
            external_ref, idempotency_key, reversal_of, note,
            is_flagged, flag_reason, created_by)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            tx_id, firm_id, client_id, tx_type.value, str(signed), currency,
            str(txn_date), external_ref, ikey, reversal_of, note,
            1 if is_flagged else 0, flag_reason, created_by,
        ),
    )
    invalidate_caches_for_txn(
        conn,
        firm_id=firm_id,
        client_id=client_id,
        currency=currency,
        txn_date_str=str(txn_date),
    )
    row = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    return Transaction.from_row(row)


def _tx_to_schema(tx: Transaction) -> TransactionRead:
    return TransactionRead(
        id=tx.id,
        client_id=tx.client_id,
        type=tx.type.value,
        amount=tx.amount,
        currency=tx.currency,
        txn_date=tx.txn_date,
        external_ref=tx.external_ref,
        reversal_of=tx.reversal_of,
        note=tx.note,
        is_flagged=tx.is_flagged,
        flag_reason=tx.flag_reason,
        created_at=tx.created_at,
    )


# ---------------------------------------------------------------------------
# Single transaction
# ---------------------------------------------------------------------------

@router.post("/transactions", response_model=TransactionRead, status_code=201)
def create_transaction(
    body: TransactionIn,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
    firm: Firm = Depends(get_current_firm),
    actor: ApiKey = Depends(advisor_or_admin),
):
    """Create a single transaction. Returns 200 + existing on duplicate (idempotent)."""
    client = get_or_create_client(conn, firm.id, body.client_ref)
    ikey = compute_idempotency_key(
        firm.id, client.id, body.type.value, body.amount,
        body.currency, body.txn_date, body.external_ref,
    )

    existing = find_duplicate(conn, firm.id, ikey)
    if existing:
        response.status_code = 200
        return _tx_to_schema(existing)

    is_flagged, flag_reason = evaluate_suspicious_flag(
        conn, firm_id=firm.id, client_id=client.id,
        amount=body.amount, currency=body.currency,
    )

    try:
        tx = _insert_transaction(
            conn,
            firm_id=firm.id, client_id=client.id, tx_type=body.type,
            amount=body.amount, currency=body.currency, txn_date=body.txn_date,
            external_ref=body.external_ref, ikey=ikey,
            note=body.note, is_flagged=is_flagged, flag_reason=flag_reason,
            created_by=actor.id,
        )
    except sqlite3.IntegrityError:
        # Concurrent duplicate insert won the race — return existing idempotently
        conn.rollback()
        existing = find_duplicate(conn, firm.id, ikey)
        if existing:
            response.status_code = 200
            return _tx_to_schema(existing)
        raise

    write_audit(
        conn, firm_id=firm.id, actor_key_id=actor.id,
        action="CREATE_TRANSACTION", entity_type="transaction", entity_id=tx.id,
        meta={
            "type": body.type.value, "amount": str(body.amount),
            "currency": body.currency, "client_ref": body.client_ref,
            "flagged": is_flagged,
        },
    )
    conn.commit()
    return _tx_to_schema(tx)


# ---------------------------------------------------------------------------
# Bulk ingest — true partial success (schema + DB validation per row)
# ---------------------------------------------------------------------------

@router.post("/transactions/bulk", response_model=BulkIngestResponse, status_code=207)
def bulk_ingest(
    body: BulkIngestRequest,
    conn: sqlite3.Connection = Depends(get_db),
    firm: Firm = Depends(get_current_firm),
    actor: ApiKey = Depends(advisor_or_admin),
):
    """
    Ingest a batch of transactions with per-row validation and DB savepoints.
    Bad rows (negative amounts, unknown currencies, future dates, missing fields)
    are rejected individually with reasons; valid rows in the same file succeed.
    """
    rows: List[BulkRowResult] = []
    accepted = rejected = duplicates = 0

    for idx, raw_row in enumerate(body.transactions):
        try:
            payload = TransactionIn.model_validate(raw_row)
        except ValidationError as exc:
            msg = "; ".join(
                f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                for e in exc.errors()
            )
            rows.append(BulkRowResult(index=idx, status="rejected", reason=msg[:500]))
            rejected += 1
            continue

        sp_name = f"sp_{idx}"
        ikey: Optional[str] = None  # guard: ensure ikey is defined before IntegrityError handler
        conn.execute(f"SAVEPOINT {sp_name}")
        try:
            client = get_or_create_client(conn, firm.id, payload.client_ref)
            ikey = compute_idempotency_key(
                firm.id, client.id, payload.type.value, payload.amount,
                payload.currency, payload.txn_date, payload.external_ref,
            )

            existing = find_duplicate(conn, firm.id, ikey)
            if existing:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                rows.append(BulkRowResult(
                    index=idx, status="duplicate",
                    transaction_id=existing.id,
                    reason="Duplicate of existing transaction",
                ))
                duplicates += 1
                continue

            is_flagged, flag_reason = evaluate_suspicious_flag(
                conn, firm_id=firm.id, client_id=client.id,
                amount=payload.amount, currency=payload.currency,
            )

            tx = _insert_transaction(
                conn,
                firm_id=firm.id, client_id=client.id, tx_type=payload.type,
                amount=payload.amount, currency=payload.currency, txn_date=payload.txn_date,
                external_ref=payload.external_ref, ikey=ikey,
                note=payload.note, is_flagged=is_flagged, flag_reason=flag_reason,
                created_by=actor.id,
            )
            write_audit(
                conn, firm_id=firm.id, actor_key_id=actor.id,
                action="BULK_INGEST_ROW", entity_type="transaction", entity_id=tx.id,
                meta={"index": idx, "type": payload.type.value, "flagged": is_flagged},
            )
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            rows.append(BulkRowResult(
                index=idx, status="accepted", transaction_id=tx.id, flagged=is_flagged,
            ))
            accepted += 1

        except sqlite3.IntegrityError:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            dup = find_duplicate(conn, firm.id, ikey) if ikey is not None else None
            if dup:
                rows.append(BulkRowResult(
                    index=idx, status="duplicate", transaction_id=dup.id,
                    reason="Concurrent duplicate detected",
                ))
                duplicates += 1
            else:
                rows.append(BulkRowResult(
                    index=idx, status="rejected", reason="Database integrity error",
                ))
                rejected += 1

        except Exception as exc:  # noqa: BLE001
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            rows.append(BulkRowResult(index=idx, status="rejected", reason=str(exc)[:500]))
            rejected += 1

    conn.commit()
    return BulkIngestResponse(
        total=len(body.transactions),
        accepted=accepted, rejected=rejected, duplicates=duplicates,
        rows=rows,
    )


# ---------------------------------------------------------------------------
# Flagged suspicious transactions — ADVISOR+ only
# ---------------------------------------------------------------------------

@router.get("/transactions/flagged", response_model=List[TransactionRead])
def list_flagged_transactions(
    conn: sqlite3.Connection = Depends(get_db),
    firm: Firm = Depends(get_current_firm),
    _actor: ApiKey = Depends(advisor_or_admin),
    limit: int = Query(100, ge=1, le=500),
):
    """List flagged unusually large or anomalous transactions for compliance review."""
    rows = conn.execute(
        """SELECT * FROM transactions
           WHERE firm_id=? AND is_flagged=1
           ORDER BY created_at DESC LIMIT ?""",
        (firm.id, limit),
    ).fetchall()
    return [_tx_to_schema(Transaction.from_row(r)) for r in rows]


# ---------------------------------------------------------------------------
# Reversal — append-only correction (race-safe)
# ---------------------------------------------------------------------------

@router.post("/transactions/{tx_id}/reverse", response_model=TransactionRead, status_code=201)
def reverse_transaction(
    tx_id: str,
    body: ReversalRequest,
    conn: sqlite3.Connection = Depends(get_db),
    firm: Firm = Depends(get_current_firm),
    actor: ApiKey = Depends(advisor_or_admin),
):
    """Create an offsetting REVERSAL. Original is never modified (append-only)."""
    orig_row = conn.execute(
        "SELECT * FROM transactions WHERE id=? AND firm_id=?", (tx_id, firm.id)
    ).fetchone()
    if not orig_row:
        raise HTTPException(status_code=404, detail="Transaction not found")

    original = Transaction.from_row(orig_row)
    if original.type == TransactionType.REVERSAL:
        raise HTTPException(status_code=422, detail="Cannot reverse a reversal")

    already = conn.execute(
        "SELECT id FROM transactions WHERE reversal_of=? AND firm_id=?", (tx_id, firm.id)
    ).fetchone()
    if already:
        raise HTTPException(status_code=409, detail=f"Already reversed by {already['id']}")

    reversal_amount = -original.amount
    rev_ikey = f"reversal:{tx_id}"
    rev_id = str(uuid.uuid4())
    rev_date = str(date.today())
    rev_note = body.note or f"Reversal of {tx_id}"

    try:
        conn.execute(
            """INSERT INTO transactions
               (id, firm_id, client_id, type, amount, currency, txn_date,
                external_ref, idempotency_key, reversal_of, note, created_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rev_id, firm.id, original.client_id, TransactionType.REVERSAL.value,
                str(reversal_amount), original.currency, rev_date,
                None, rev_ikey, tx_id, rev_note, actor.id,
            ),
        )
    except sqlite3.IntegrityError:
        conn.rollback()
        raise HTTPException(status_code=409, detail=f"Transaction {tx_id} was already reversed")

    invalidate_caches_for_txn(
        conn,
        firm_id=firm.id,
        client_id=original.client_id,
        currency=original.currency,
        txn_date_str=rev_date,
    )
    write_audit(
        conn, firm_id=firm.id, actor_key_id=actor.id,
        action="CREATE_REVERSAL", entity_type="transaction", entity_id=rev_id,
        meta={"reversal_of": tx_id, "original_amount": str(original.amount)},
    )
    conn.commit()

    row = conn.execute("SELECT * FROM transactions WHERE id=?", (rev_id,)).fetchone()
    return _tx_to_schema(Transaction.from_row(row))


# ---------------------------------------------------------------------------
# Ledger (paginated transaction history)
# ---------------------------------------------------------------------------

@router.get("/clients/{client_id}/ledger", response_model=LedgerPage)
def get_ledger(
    client: Client = Depends(get_client_scoped),
    firm: Firm = Depends(get_current_firm),
    _actor: ApiKey = Depends(advisor_or_admin),
    conn: sqlite3.Connection = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    currency: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None),
    to_date: Optional[str] = Query(None),
):
    """Paginated transaction history for a client. ADVISOR+ only."""
    where = ["firm_id=?", "client_id=?"]
    params: list = [firm.id, client.id]

    if currency:
        where.append("currency=?")
        params.append(currency)
    if from_date:
        where.append("txn_date>=?")
        params.append(from_date)
    if to_date:
        where.append("txn_date<=?")
        params.append(to_date)

    where_sql = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM transactions WHERE {where_sql}", params).fetchone()[0]

    offset = (page - 1) * page_size
    rows = conn.execute(
        f"SELECT * FROM transactions WHERE {where_sql} ORDER BY txn_date DESC, created_at DESC LIMIT ? OFFSET ?",
        params + [page_size, offset],
    ).fetchall()

    txns = [_tx_to_schema(Transaction.from_row(r)) for r in rows]
    return LedgerPage(client_id=client.id, page=page, page_size=page_size, total=total, transactions=txns)


# ---------------------------------------------------------------------------
# Monthly summary
# ---------------------------------------------------------------------------

@router.get("/clients/{client_id}/summary", response_model=MonthlySummary)
def monthly_summary(
    client: Client = Depends(get_client_scoped),
    firm: Firm = Depends(get_current_firm),
    _actor: ApiKey = Depends(any_role),
    conn: sqlite3.Connection = Depends(get_db),
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    currency: str = Query("USD"),
):
    data = compute_monthly_summary(
        conn, firm_id=firm.id, client_id=client.id,
        currency=currency, year=year, month=month,
    )
    return MonthlySummary(client_id=client.id, year=year, month=month, currency=currency, **data)


# ---------------------------------------------------------------------------
# CSV export (streaming)
# ---------------------------------------------------------------------------

@router.get("/clients/{client_id}/export.csv")
def export_csv(
    client: Client = Depends(get_client_scoped),
    firm: Firm = Depends(get_current_firm),
    _actor: ApiKey = Depends(advisor_or_admin),
    conn: sqlite3.Connection = Depends(get_db),
):
    cursor = conn.execute(
        "SELECT * FROM transactions WHERE firm_id=? AND client_id=? ORDER BY txn_date, created_at",
        (firm.id, client.id),
    )

    def _generate():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "type", "amount", "currency", "txn_date",
                         "external_ref", "reversal_of", "is_flagged", "note", "created_at"])
        yield buf.getvalue()
        while True:
            batch = cursor.fetchmany(500)
            if not batch:
                break
            buf.seek(0)
            buf.truncate(0)
            for r in batch:
                writer.writerow([
                    r["id"], r["type"], r["amount"], r["currency"], r["txn_date"],
                    r["external_ref"] or "", r["reversal_of"] or "",
                    bool(r["is_flagged"]), r["note"] or "", r["created_at"],
                ])
            yield buf.getvalue()

    headers = {"Content-Disposition": f'attachment; filename="ledger_{client.external_ref}.csv"'}
    return StreamingResponse(_generate(), media_type="text/csv", headers=headers)
