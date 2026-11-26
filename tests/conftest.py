"""
conftest.py — Shared test fixtures.
"""
import os
import sqlite3
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

# Ensure repo root is importable regardless of pytest version
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.auth import generate_raw_key, hash_key
from app.database import init_db
from app.dependencies import get_db
from app.main import create_app
from app.rate_limit import firm_limiter


def make_in_memory_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    init_db(conn)
    return conn


def _seed_firm(conn: sqlite3.Connection, name: str):
    firm_id = str(uuid.uuid4())
    conn.execute("INSERT INTO firms (id, name) VALUES (?, ?)", (firm_id, name))

    keys = {}
    for role in ("ADMIN", "ADVISOR", "SUPPORT"):
        raw = generate_raw_key()
        kid = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO api_keys (id, firm_id, key_hash, role, label) VALUES (?,?,?,?,?)",
            (kid, firm_id, hash_key(raw), role, role),
        )
        keys[role] = raw

    conn.commit()
    return firm_id, keys["ADMIN"], keys["ADVISOR"], keys["SUPPORT"]


@pytest.fixture()
def setup():
    """Return (conn, test_client, firm_a_tuple, firm_b_tuple) per test."""
    firm_limiter.reset()
    conn = make_in_memory_conn()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: conn

    tc = TestClient(app, raise_server_exceptions=True)

    firm_a = _seed_firm(conn, "Northbridge Advisory")
    b_id = str(uuid.uuid4())
    conn.execute("INSERT INTO firms (id, name) VALUES (?, ?)", (b_id, "Rival Firm"))
    b_raw = generate_raw_key()
    b_kid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO api_keys (id, firm_id, key_hash, role, label) VALUES (?,?,?,?,?)",
        (b_kid, b_id, hash_key(b_raw), "ADMIN", "admin"),
    )
    conn.commit()
    firm_b = (b_id, b_raw)

    try:
        yield conn, tc, firm_a, firm_b
    finally:
        conn.close()


def tx_payload(
    client_ref="CLIENT-001",
    amount="1000.00",
    tx_type="DEPOSIT",
    txn_date="2024-01-15",
    currency="USD",
    external_ref=None,
    note=None,
):
    p = {
        "client_ref": client_ref,
        "type": tx_type,
        "amount": amount,
        "currency": currency,
        "txn_date": txn_date,
    }
    if external_ref:
        p["external_ref"] = external_ref
    if note:
        p["note"] = note
    return p
