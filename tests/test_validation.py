"""
test_validation.py — Input validation tests.
"""
from tests.conftest import tx_payload


def test_reject_negative_amount(setup):
    _, tc, (_, admin, advisor, _), _ = setup
    r = tc.post("/v1/transactions", json=tx_payload(amount="-500.00"), headers={"X-API-Key": advisor})
    assert r.status_code == 422


def test_reject_zero_amount(setup):
    _, tc, (_, _, advisor, _), _ = setup
    r = tc.post("/v1/transactions", json=tx_payload(amount="0"), headers={"X-API-Key": advisor})
    assert r.status_code == 422


def test_reject_future_date(setup):
    _, tc, (_, _, advisor, _), _ = setup
    r = tc.post("/v1/transactions", json=tx_payload(txn_date="2099-01-01"), headers={"X-API-Key": advisor})
    assert r.status_code == 422
    assert "future" in r.text.lower()


def test_reject_bad_currency(setup):
    _, tc, (_, _, advisor, _), _ = setup
    r = tc.post("/v1/transactions", json=tx_payload(currency="usd"), headers={"X-API-Key": advisor})
    assert r.status_code == 422


def test_reject_missing_client_ref(setup):
    _, tc, (_, _, advisor, _), _ = setup
    payload = tx_payload()
    del payload["client_ref"]
    r = tc.post("/v1/transactions", json=payload, headers={"X-API-Key": advisor})
    assert r.status_code == 422


def test_reject_reversal_type_directly(setup):
    _, tc, (_, _, advisor, _), _ = setup
    r = tc.post("/v1/transactions", json=tx_payload(tx_type="REVERSAL"), headers={"X-API-Key": advisor})
    assert r.status_code == 422
    assert "reversal" in r.text.lower()


def test_reject_missing_api_key(setup):
    _, tc, _, _ = setup
    r = tc.post("/v1/transactions", json=tx_payload())
    assert r.status_code == 401


def test_reject_invalid_api_key(setup):
    _, tc, _, _ = setup
    r = tc.post("/v1/transactions", json=tx_payload(), headers={"X-API-Key": "not-a-real-key"})
    assert r.status_code == 401
