"""
services.py — Pure business logic, decoupled from HTTP layer.

- Exact Decimal math everywhere (zero floats)
- Snapshot-accelerated point-in-time balances with automatic cache invalidation
- Cached closed-month summaries for fast reporting on large clients
- Suspicious-activity / large-amount flagging
- Race-safe client lookup & idempotency
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import date
from decimal import Decimal
from typing import Optional, Tuple

from app.models import Client, Transaction, TransactionType

LARGE_AMOUNT_THRESHOLD = Decimal(os.getenv("LARGE_AMOUNT_THRESHOLD", "100000"))


# ---------------------------------------------------------------------------
# Idempotency key
# ---------------------------------------------------------------------------

def compute_idempotency_key(
    firm_id: str,
    client_id: str,
    tx_type: str,
    amount: Decimal,
    currency: str,
    txn_date,
    external_ref: Optional[str],
) -> str:
    """Deterministic deduplication fingerprint."""
    if external_ref:
        payload = f"{firm_id}:{external_ref}"
    else:
        payload = f"{firm_id}:{client_id}:{tx_type}:{amount}:{currency}:{txn_date}"
    return hashlib.sha256(payload.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Suspicious activity / unusually large amount detection
# ---------------------------------------------------------------------------

def evaluate_suspicious_flag(
    conn: sqlite3.Connection,
    *,
    firm_id: str,
    client_id: str,
    amount: Decimal,
    currency: str,
) -> Tuple[bool, Optional[str]]:
    """
    Flag unusually large amounts without blocking legitimate business:
    1. Exceeds global/firm large-amount threshold (default 100,000)
    2. Or > 5x the client's historical average in that currency (when >= 3 prior txns)
    """
    if amount >= LARGE_AMOUNT_THRESHOLD:
        return True, f"Amount {amount} >= large-amount threshold {LARGE_AMOUNT_THRESHOLD}"

    rows = conn.execute(
        "SELECT amount FROM transactions WHERE firm_id=? AND client_id=? AND currency=?",
        (firm_id, client_id, currency),
    ).fetchall()
    if len(rows) >= 3:
        total_abs = sum((abs(Decimal(r["amount"])) for r in rows), Decimal("0"))
        avg = total_abs / Decimal(len(rows))
        if avg > Decimal("0") and amount > avg * Decimal("5"):
            return True, f"Amount {amount} exceeds 5x client historical avg ({avg:.2f})"

    return False, None


# ---------------------------------------------------------------------------
# Audit logging
# ---------------------------------------------------------------------------

def write_audit(
    conn: sqlite3.Connection,
    *,
    firm_id: str,
    actor_key_id: Optional[str],
    action: str,
    entity_type: str,
    entity_id: str,
    meta: Optional[dict] = None,
) -> None:
    """Write audit entry inside the caller's DB transaction."""
    conn.execute(
        """INSERT INTO audit_logs (firm_id, actor_key_id, action, entity_type, entity_id, meta)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (firm_id, actor_key_id, action, entity_type, entity_id,
         json.dumps(meta) if meta else None),
    )


# ---------------------------------------------------------------------------
# Cache invalidation on writes (snapshots & monthly summaries)
# ---------------------------------------------------------------------------

def invalidate_caches_for_txn(
    conn: sqlite3.Connection,
    *,
    firm_id: str,
    client_id: str,
    currency: str,
    txn_date_str: str,
) -> None:
    """
    Keep snapshots and monthly summary caches 100% consistent if a backdated
    transaction or reversal lands in a previously cached period.
    """
    conn.execute(
        """DELETE FROM balance_snapshots
           WHERE firm_id=? AND client_id=? AND currency=? AND period_end >= ?""",
        (firm_id, client_id, currency, txn_date_str),
    )
    dt = date.fromisoformat(txn_date_str)
    conn.execute(
        """DELETE FROM monthly_summaries
           WHERE firm_id=? AND client_id=? AND currency=? AND year=? AND month=?""",
        (firm_id, client_id, currency, dt.year, dt.month),
    )


# ---------------------------------------------------------------------------
# Balance calculation (exact Decimal + snapshot acceleration)
# ---------------------------------------------------------------------------

def compute_balance(
    conn: sqlite3.Connection,
    *,
    firm_id: str,
    client_id: str,
    currency: str,
    as_of: Optional[str] = None,
) -> Decimal:
    """
    Point-in-time balance using exact Decimal summation, accelerated by
    the latest valid snapshot <= as_of.
    """
    target_date = as_of or date.today().isoformat()

    snap = conn.execute(
        """SELECT period_end, balance FROM balance_snapshots
           WHERE firm_id=? AND client_id=? AND currency=? AND period_end <= ?
           ORDER BY period_end DESC LIMIT 1""",
        (firm_id, client_id, currency, target_date),
    ).fetchone()

    if snap:
        base_balance = Decimal(snap["balance"])
        snap_date = snap["period_end"]
        if snap_date == target_date:
            return base_balance
        rows = conn.execute(
            """SELECT amount FROM transactions
               WHERE firm_id=? AND client_id=? AND currency=?
                 AND txn_date > ? AND txn_date <= ?""",
            (firm_id, client_id, currency, snap_date, target_date),
        ).fetchall()
    else:
        base_balance = Decimal("0")
        if as_of:
            rows = conn.execute(
                """SELECT amount FROM transactions
                   WHERE firm_id=? AND client_id=? AND currency=? AND txn_date <= ?""",
                (firm_id, client_id, currency, as_of),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT amount FROM transactions
                   WHERE firm_id=? AND client_id=? AND currency=?""",
                (firm_id, client_id, currency),
            ).fetchall()

    total = base_balance + sum((Decimal(r["amount"]) for r in rows), Decimal("0"))

    # Materialize a snapshot for closed historical dates so repeat quarter-end lookups are O(1)
    if as_of and as_of < date.today().isoformat() and (not snap or snap["period_end"] < as_of):
        conn.execute(
            """INSERT OR REPLACE INTO balance_snapshots
               (firm_id, client_id, currency, period_end, balance)
               VALUES (?, ?, ?, ?, ?)""",
            (firm_id, client_id, currency, as_of, str(total)),
        )
        conn.commit()

    return total


def get_all_currencies(conn: sqlite3.Connection, firm_id: str, client_id: str) -> list:
    rows = conn.execute(
        "SELECT DISTINCT currency FROM transactions WHERE firm_id=? AND client_id=?",
        (firm_id, client_id),
    ).fetchall()
    return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Monthly summary (exact Decimal + closed-month materialization)
# ---------------------------------------------------------------------------

def compute_monthly_summary(
    conn: sqlite3.Connection,
    *,
    firm_id: str,
    client_id: str,
    currency: str,
    year: int,
    month: int,
) -> dict:
    """
    Aggregate inflows, outflows, fees, net change for a calendar month
    using exact Decimal arithmetic. Closed past months are cached in
    monthly_summaries for O(1) repeat reads.
    """
    today = date.today()
    is_closed_month = (year, month) < (today.year, today.month)

    if is_closed_month:
        cached = conn.execute(
            """SELECT inflows, outflows, fees, net_change, tx_count
               FROM monthly_summaries
               WHERE firm_id=? AND client_id=? AND currency=? AND year=? AND month=?""",
            (firm_id, client_id, currency, year, month),
        ).fetchone()
        if cached:
            return {
                "inflows": Decimal(cached["inflows"]),
                "outflows": Decimal(cached["outflows"]),
                "fees": Decimal(cached["fees"]),
                "net_change": Decimal(cached["net_change"]),
                "tx_count": cached["tx_count"],
            }

    month_prefix = f"{year:04d}-{month:02d}-"
    rows = conn.execute(
        """SELECT type, amount FROM transactions
           WHERE firm_id=? AND client_id=? AND currency=?
             AND txn_date LIKE ?""",
        (firm_id, client_id, currency, month_prefix + "%"),
    ).fetchall()

    inflows = Decimal("0")
    outflows = Decimal("0")
    fees = Decimal("0")
    rev = Decimal("0")

    for r in rows:
        amt = Decimal(r["amount"])
        t = r["type"]
        if t in (TransactionType.DEPOSIT.value, TransactionType.TRANSFER_IN.value):
            inflows += amt
        elif t == TransactionType.FEE.value:
            fees += abs(amt)
            outflows += abs(amt)
        elif t in (TransactionType.WITHDRAWAL.value, TransactionType.TRANSFER_OUT.value):
            outflows += abs(amt)
        elif t == TransactionType.REVERSAL.value:
            rev += amt

    net_change = inflows - outflows + rev
    result = {
        "inflows": inflows,
        "outflows": outflows,
        "fees": fees,
        "net_change": net_change,
        "tx_count": len(rows),
    }

    if is_closed_month:
        conn.execute(
            """INSERT OR REPLACE INTO monthly_summaries
               (firm_id, client_id, currency, year, month, inflows, outflows, fees, net_change, tx_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                firm_id, client_id, currency, year, month,
                str(inflows), str(outflows), str(fees), str(net_change), len(rows),
            ),
        )
        conn.commit()

    return result


# ---------------------------------------------------------------------------
# Client helpers (race-safe)
# ---------------------------------------------------------------------------

def get_or_create_client(conn: sqlite3.Connection, firm_id: str, external_ref: str) -> Client:
    """Find or create a client by external_ref within a firm (race-safe)."""
    row = conn.execute(
        "SELECT * FROM clients WHERE firm_id=? AND external_ref=?",
        (firm_id, external_ref),
    ).fetchone()
    if row:
        return Client.from_row(row)

    new_id = str(uuid.uuid4())
    try:
        conn.execute(
            "INSERT INTO clients (id, firm_id, external_ref) VALUES (?, ?, ?)",
            (new_id, firm_id, external_ref),
        )
    except sqlite3.IntegrityError:
        pass  # concurrent creator won
    row = conn.execute(
        "SELECT * FROM clients WHERE firm_id=? AND external_ref=?",
        (firm_id, external_ref),
    ).fetchone()
    return Client.from_row(row)


def find_duplicate(conn: sqlite3.Connection, firm_id: str, ikey: str) -> Optional[Transaction]:
    row = conn.execute(
        "SELECT * FROM transactions WHERE firm_id=? AND idempotency_key=?",
        (firm_id, ikey),
    ).fetchone()
    return Transaction.from_row(row) if row else None
