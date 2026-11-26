"""
test_dedup.py — Duplicate detection tests.
"""
from tests.conftest import tx_payload


def test_exact_duplicate_returns_same_id(setup):
    """Submitting identical payload twice must return the same transaction id."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    payload = tx_payload(external_ref="CUST-001")

    r1 = tc.post("/v1/transactions", json=payload, headers=h)
    assert r1.status_code in (200, 201)
    r2 = tc.post("/v1/transactions", json=payload, headers=h)
    assert r2.status_code in (200, 201)
    assert r1.json()["id"] == r2.json()["id"]


def test_different_external_ref_creates_new(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    r1 = tc.post("/v1/transactions", json=tx_payload(external_ref="REF-A"), headers=h)
    r2 = tc.post("/v1/transactions", json=tx_payload(external_ref="REF-B"), headers=h)
    assert r1.json()["id"] != r2.json()["id"]


def test_bulk_dedup_reported_not_rejected(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}

    # Pre-create
    tc.post("/v1/transactions", json=tx_payload(external_ref="BULK-DEDUP-001"), headers=h)

    bulk = {"transactions": [
        tx_payload(external_ref="BULK-DEDUP-001"),  # duplicate
        tx_payload(external_ref="BULK-DEDUP-002"),  # new
    ]}
    r = tc.post("/v1/transactions/bulk", json=bulk, headers=h)
    assert r.status_code == 207
    body = r.json()
    assert body["duplicates"] == 1
    assert body["accepted"] == 1
    assert body["rejected"] == 0
    statuses = {row["index"]: row["status"] for row in body["rows"]}
    assert statuses[0] == "duplicate"
    assert statuses[1] == "accepted"


def test_content_hash_dedup_without_external_ref(setup):
    """Same payload without external_ref still deduplicates."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    payload = tx_payload()  # no external_ref

    r1 = tc.post("/v1/transactions", json=payload, headers=h)
    r2 = tc.post("/v1/transactions", json=payload, headers=h)
    assert r1.json()["id"] == r2.json()["id"]
