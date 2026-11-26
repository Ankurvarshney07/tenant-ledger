"""
test_concurrency_and_features.py — Concurrency, bootstrap, flagging, summaries, rate-limiting, CSV.
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import sqlite3
import tempfile
import os

from fastapi.testclient import TestClient

from app.database import _make_connection, init_db
from app.dependencies import get_db
from app.main import create_app
from app.rate_limit import FirmRateLimiter
from tests.conftest import tx_payload


def test_firm_bootstrap_and_key_creation(setup):
    """POST /v1/firms returns an immediately usable bootstrap ADMIN API key."""
    _, tc, _, _ = setup

    r_firm = tc.post("/v1/firms", json={"name": "Acme Wealth"})
    assert r_firm.status_code == 201
    firm_data = r_firm.json()
    admin_key = firm_data["admin_api_key"]
    firm_id = firm_data["id"]

    # Use bootstrap key to create an ADVISOR key
    r_key = tc.post(
        f"/v1/firms/{firm_id}/api-keys",
        json={"role": "ADVISOR", "label": "ops-advisor"},
        headers={"X-API-Key": admin_key},
    )
    assert r_key.status_code == 201
    advisor_key = r_key.json()["raw_key"]

    # Advisor key works for posting transactions
    r_tx = tc.post(
        "/v1/transactions",
        json=tx_payload("ACME-C1", "420.50", external_ref="ACME-1"),
        headers={"X-API-Key": advisor_key},
    )
    assert r_tx.status_code == 201


def test_exact_decimal_precision(setup):
    """Classic 0.1 + 0.2 floating point trap must sum to exact 0.3."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = tc.post("/v1/clients", json={"external_ref": "DEC-C"}, headers=h).json()["id"]

    tc.post("/v1/transactions", json=tx_payload("DEC-C", "0.10", external_ref="D-01"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("DEC-C", "0.20", external_ref="D-02"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("DEC-C", "1000000.00000001", external_ref="D-03"), headers=h)

    bal = tc.get(f"/v1/clients/{cid}/balance", headers=h).json()[0]["balance"]
    assert Decimal(bal) == Decimal("1000000.30000001")


def test_snapshot_and_monthly_summary_invalidate_on_backdated_txn(setup):
    """Cached quarter-end snapshot & monthly summary update cleanly when a backdated tx arrives."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = tc.post("/v1/clients", json={"external_ref": "SNAP-C"}, headers=h).json()["id"]

    tc.post("/v1/transactions", json=tx_payload(
        "SNAP-C", "1000.00", "DEPOSIT", txn_date="2024-03-10", external_ref="S-1"
    ), headers=h)
    tc.post("/v1/transactions", json=tx_payload(
        "SNAP-C", "50.00", "FEE", txn_date="2024-03-15", external_ref="S-2"
    ), headers=h)

    # First read populates snapshot (2024-03-31) & closed-month summary (2024-03)
    b1 = Decimal(tc.get(f"/v1/clients/{cid}/balance?as_of=2024-03-31", headers=h).json()[0]["balance"])
    assert b1 == Decimal("950.00")

    s1 = tc.get(f"/v1/clients/{cid}/summary?year=2024&month=3&currency=USD", headers=h).json()
    assert Decimal(s1["inflows"]) == Decimal("1000.00")
    assert Decimal(s1["outflows"]) == Decimal("50.00")
    assert Decimal(s1["fees"]) == Decimal("50.00")
    assert Decimal(s1["net_change"]) == Decimal("950.00")
    assert s1["tx_count"] == 2

    # Now a late/backdated deposit arrives for 2024-03-25
    tc.post("/v1/transactions", json=tx_payload(
        "SNAP-C", "250.00", "DEPOSIT", txn_date="2024-03-25", external_ref="S-LATE"
    ), headers=h)

    # Snapshot & summary must reflect the backdated transaction
    b2 = Decimal(tc.get(f"/v1/clients/{cid}/balance?as_of=2024-03-31", headers=h).json()[0]["balance"])
    assert b2 == Decimal("1200.00")

    s2 = tc.get(f"/v1/clients/{cid}/summary?year=2024&month=3&currency=USD", headers=h).json()
    assert Decimal(s2["net_change"]) == Decimal("1200.00")
    assert s2["tx_count"] == 3


def test_large_amount_flagging(setup):
    """Unusually large transactions are flagged for review without blocking ingest."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}

    r = tc.post("/v1/transactions", json=tx_payload(
        "WHALE-1", "250000.00", "DEPOSIT", external_ref="BIG-001"
    ), headers=h)
    assert r.status_code == 201
    data = r.json()
    assert data["is_flagged"] is True
    assert "threshold" in data["flag_reason"].lower()

    flagged = tc.get("/v1/transactions/flagged", headers=h).json()
    assert any(tx["id"] == data["id"] for tx in flagged)


def test_csv_export(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = tc.post("/v1/clients", json={"external_ref": "CSV-C"}, headers=h).json()["id"]
    tc.post("/v1/transactions", json=tx_payload("CSV-C", "500.00", external_ref="CSV-1"), headers=h)

    r = tc.get(f"/v1/clients/{cid}/export.csv", headers=h)
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    lines = r.text.strip().splitlines()
    assert len(lines) == 2
    assert "CSV-1" in lines[1]


def test_rate_limiter_enforces_burst():
    limiter = FirmRateLimiter(rate_per_sec=1.0, capacity=2)
    assert limiter.allow("firm-1")[0] is True
    assert limiter.allow("firm-1")[0] is True
    assert limiter.allow("firm-1")[0] is False
    # Other firm has an independent bucket
    assert limiter.allow("firm-2")[0] is True


def test_concurrent_duplicate_submissions_and_reversals():
    """Parallel requests with the same external_ref or reversal target must never double-count."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "concurrent.db")
        init_conn = _make_connection(db_path)
        init_db(init_conn)
        init_conn.close()

        app = create_app()
        # Use a per-call connection so threads don't share one sqlite3.Connection object
        def _thread_db():
            return _make_connection(db_path)

        app.dependency_overrides[get_db] = _thread_db
        tc = TestClient(app)

        firm = tc.post("/v1/firms", json={"name": "Concurrent Firm"}).json()
        h = {"X-API-Key": firm["admin_api_key"]}
        cid = tc.post("/v1/clients", json={"external_ref": "CONC-C"}, headers=h).json()["id"]

        payload = tx_payload("CONC-C", "100.00", external_ref="RACE-EXT-1")

        def _submit(_):
            return tc.post("/v1/transactions", json=payload, headers=h)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_submit, range(6)))

        ids = {r.json()["id"] for r in results if r.status_code in (200, 201)}
        assert len(ids) == 1
        bal = Decimal(tc.get(f"/v1/clients/{cid}/balance", headers=h).json()[0]["balance"])
        assert bal == Decimal("100.00")

        # Concurrent reversals of that single tx: exactly one succeeds (201), others get 409
        tx_id = next(iter(ids))

        def _reverse(_):
            return tc.post(f"/v1/transactions/{tx_id}/reverse", json={}, headers=h)

        with ThreadPoolExecutor(max_workers=4) as pool:
            rev_results = list(pool.map(_reverse, range(4)))

        codes = [r.status_code for r in rev_results]
        assert codes.count(201) == 1
        assert codes.count(409) == 3
        bal_after = Decimal(tc.get(f"/v1/clients/{cid}/balance", headers=h).json()[0]["balance"])
        assert bal_after == Decimal("0")
