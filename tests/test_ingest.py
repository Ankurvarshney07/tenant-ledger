"""
test_ingest.py — Bulk ingest partial success tests.
"""
from decimal import Decimal
from tests.conftest import tx_payload


def test_bulk_all_valid(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    bulk = {"transactions": [tx_payload("BULK-C1", external_ref=f"BV-{i}") for i in range(5)]}
    r = tc.post("/v1/transactions/bulk", json=bulk, headers=h)
    assert r.status_code == 207
    body = r.json()
    assert body["accepted"] == 5
    assert body["rejected"] == 0
    assert body["duplicates"] == 0


def test_bulk_bad_rows_do_not_block_good_rows(setup):
    """Negative amounts, unknown currencies, future dates, missing fields fail per-row only."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}

    bad_missing = tx_payload("BULK-MIX-C", "100.00", external_ref="MIX-MISSING")
    del bad_missing["client_ref"]

    bulk = {
        "transactions": [
            tx_payload("BULK-MIX-C", "1000.00", external_ref="MIX-GOOD-1"),
            tx_payload("BULK-MIX-C", "-999.00", external_ref="MIX-NEG"),
            tx_payload("BULK-MIX-C", "250.00", currency="ZZZ", external_ref="MIX-BAD-CCY"),
            tx_payload("BULK-MIX-C", "250.00", txn_date="2099-01-01", external_ref="MIX-FUTURE"),
            bad_missing,
            tx_payload("BULK-MIX-C", "500.00", external_ref="MIX-GOOD-2"),
        ]
    }
    r = tc.post("/v1/transactions/bulk", json=bulk, headers=h)
    assert r.status_code == 207
    body = r.json()
    assert body["total"] == 6
    assert body["accepted"] == 2
    assert body["rejected"] == 4
    assert body["duplicates"] == 0

    statuses = {row["index"]: row["status"] for row in body["rows"]}
    assert statuses[0] == "accepted"
    assert statuses[1] == "rejected"
    assert statuses[2] == "rejected"
    assert statuses[3] == "rejected"
    assert statuses[4] == "rejected"
    assert statuses[5] == "accepted"

    # Confirm the 2 good rows actually updated the client's balance
    c_resp = tc.post("/v1/clients", json={"external_ref": "BULK-MIX-C"}, headers=h)
    cid = c_resp.json()["id"]
    bal_resp = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    assert Decimal(bal_resp.json()[0]["balance"]) == Decimal("1500.00")


def test_bulk_duplicate_mid_batch(setup):
    """Duplicate mid-batch should not block surrounding rows."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}

    tc.post("/v1/transactions", json=tx_payload(external_ref="DUP-PRE"), headers=h)

    bulk = {"transactions": [
        tx_payload("CLIENT-001", external_ref="NEW-1"),
        tx_payload("CLIENT-001", external_ref="DUP-PRE"),
        tx_payload("CLIENT-001", external_ref="NEW-2"),
    ]}
    r = tc.post("/v1/transactions/bulk", json=bulk, headers=h)
    assert r.status_code == 207
    body = r.json()
    assert body["accepted"] == 2
    assert body["duplicates"] == 1
    assert body["rejected"] == 0


def test_bulk_requires_at_least_one_transaction(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    r = tc.post("/v1/transactions/bulk", json={"transactions": []}, headers=h)
    assert r.status_code == 422


def test_audit_entries_created_for_bulk(setup):
    _, tc, (_, admin, advisor, _), _ = setup
    h_adv = {"X-API-Key": advisor}
    h_adm = {"X-API-Key": admin}

    bulk = {"transactions": [tx_payload("AUDIT-BULK", external_ref=f"AB-{i}") for i in range(3)]}
    r = tc.post("/v1/transactions/bulk", json=bulk, headers=h_adv)
    assert r.json()["accepted"] == 3

    r_audit = tc.get("/v1/audit?action=BULK_INGEST_ROW", headers=h_adm)
    assert r_audit.status_code == 200
    assert len(r_audit.json()) >= 3


def test_bulk_all_rows_different_currencies(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    bulk = {"transactions": [
        tx_payload("MULTI-C", "100", currency="USD", external_ref="MC-1"),
        tx_payload("MULTI-C", "200", currency="EUR", external_ref="MC-2"),
        tx_payload("MULTI-C", "300", currency="GBP", external_ref="MC-3"),
    ]}
    r = tc.post("/v1/transactions/bulk", json=bulk, headers=h)
    assert r.json()["accepted"] == 3
