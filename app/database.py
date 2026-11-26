"""
database.py — SQLite connection management (PostgreSQL-ready schema).

Uses Python's built-in sqlite3 with:
- WAL mode for concurrent reads alongside writes
- Foreign keys enforced
- busy_timeout=5000ms for write contention safety
- Snapshot & monthly summary cache tables for O(1) closed-period reads at scale
"""
from __future__ import annotations

import os
import sqlite3
import threading
from typing import Optional

DATABASE_PATH = os.getenv("DATABASE_PATH", "./ledger.db")

_local = threading.local()


def _make_connection(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def get_conn() -> sqlite3.Connection:
    """Return a thread-local connection (or recreate if closed)."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = _make_connection(DATABASE_PATH)
        _local.conn = conn
    return conn


def init_db(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create all tables and indexes (idempotent)."""
    c = conn or get_conn()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS firms (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            is_active   INTEGER NOT NULL DEFAULT 1,
            created_at  TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS api_keys (
            id          TEXT PRIMARY KEY,
            firm_id     TEXT NOT NULL REFERENCES firms(id),
            key_hash    TEXT NOT NULL UNIQUE,
            role        TEXT NOT NULL CHECK(role IN ('ADMIN','ADVISOR','SUPPORT')),
            label       TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            revoked_at  TEXT
        );

        CREATE TABLE IF NOT EXISTS clients (
            id           TEXT PRIMARY KEY,
            firm_id      TEXT NOT NULL REFERENCES firms(id),
            external_ref TEXT NOT NULL,
            created_at   TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(firm_id, external_ref)
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id               TEXT PRIMARY KEY,
            firm_id          TEXT NOT NULL REFERENCES firms(id),
            client_id        TEXT NOT NULL REFERENCES clients(id),
            type             TEXT NOT NULL CHECK(type IN (
                                 'DEPOSIT','WITHDRAWAL','FEE',
                                 'TRANSFER_IN','TRANSFER_OUT','REVERSAL')),
            amount           TEXT NOT NULL,
            currency         TEXT NOT NULL,
            txn_date         TEXT NOT NULL,
            external_ref     TEXT,
            idempotency_key  TEXT NOT NULL,
            reversal_of      TEXT REFERENCES transactions(id),
            note             TEXT,
            is_flagged       INTEGER NOT NULL DEFAULT 0,
            flag_reason      TEXT,
            created_at       TEXT NOT NULL DEFAULT (datetime('now')),
            created_by       TEXT REFERENCES api_keys(id),
            UNIQUE(firm_id, idempotency_key)
        );

        CREATE INDEX IF NOT EXISTS ix_tx_firm_client_date
            ON transactions(firm_id, client_id, currency, txn_date);
        CREATE INDEX IF NOT EXISTS ix_tx_firm_date
            ON transactions(firm_id, txn_date);
        CREATE INDEX IF NOT EXISTS ix_tx_firm_flagged
            ON transactions(firm_id, is_flagged, created_at);
        CREATE INDEX IF NOT EXISTS ix_tx_reversal_of
            ON transactions(firm_id, reversal_of);

        CREATE TABLE IF NOT EXISTS balance_snapshots (
            firm_id      TEXT NOT NULL REFERENCES firms(id),
            client_id    TEXT NOT NULL REFERENCES clients(id),
            currency     TEXT NOT NULL,
            period_end   TEXT NOT NULL,
            balance      TEXT NOT NULL,
            computed_at  TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (firm_id, client_id, currency, period_end)
        );

        CREATE TABLE IF NOT EXISTS monthly_summaries (
            firm_id      TEXT NOT NULL REFERENCES firms(id),
            client_id    TEXT NOT NULL REFERENCES clients(id),
            currency     TEXT NOT NULL,
            year         INTEGER NOT NULL,
            month        INTEGER NOT NULL,
            inflows      TEXT NOT NULL,
            outflows     TEXT NOT NULL,
            fees         TEXT NOT NULL,
            net_change   TEXT NOT NULL,
            tx_count     INTEGER NOT NULL,
            computed_at  TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (firm_id, client_id, currency, year, month)
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            firm_id      TEXT NOT NULL,
            actor_key_id TEXT,
            action       TEXT NOT NULL,
            entity_type  TEXT NOT NULL,
            entity_id    TEXT NOT NULL,
            meta         TEXT,
            created_at   TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS ix_audit_firm
            ON audit_logs(firm_id, created_at);
    """)
    c.commit()
