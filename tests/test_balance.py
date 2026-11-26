"""
test_balance.py — Balance correctness and point-in-time query tests.
"""
from decimal import Decimal
from tests.conftest import tx_payload


def _register(tc, headers, ref):
    r = tc.post("/v1/clients", json={"external_ref": ref}, headers=headers)
    assert r.status_code in (200, 201)
    return r.json()["id"]


def test_deposit_increases_balance(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = _register(tc, h, "BAL-001")

    tc.post("/v1/transactions", json=tx_payload("BAL-001", "500.00", external_ref="D1"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("BAL-001", "300.00", external_ref="D2"), headers=h)

    r = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    bals = r.json()
    assert len(bals) == 1
    assert Decimal(bals[0]["balance"]) == Decimal("800.00")


def test_withdrawal_decreases_balance(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = _register(tc, h, "BAL-002")

    tc.post("/v1/transactions", json=tx_payload("BAL-002", "1000.00", "DEPOSIT", external_ref="DEP1"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("BAL-002", "250.00", "WITHDRAWAL", external_ref="WD1"), headers=h)

    r = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    bal = Decimal(r.json()[0]["balance"])
    assert bal == Decimal("750.00")


def test_point_in_time_balance(setup):
    """Balance as_of a past date must exclude later transactions."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = _register(tc, h, "BAL-PIT")

    tc.post("/v1/transactions", json=tx_payload("BAL-PIT", "1000.00", txn_date="2024-01-10", external_ref="PIT-D1"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("BAL-PIT", "500.00",  txn_date="2024-03-20", external_ref="PIT-D2"), headers=h)

    r = tc.get(f"/v1/clients/{cid}/balance?as_of=2024-01-31", headers=h)
    assert r.status_code == 200
    bal = Decimal(r.json()[0]["balance"])
    assert bal == Decimal("1000.00"), f"Expected 1000.00 but got {bal}"


def test_reversal_nets_to_zero(setup):
    """After reversing a deposit, balance returns to what it was before."""
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = _register(tc, h, "BAL-REV")

    tc.post("/v1/transactions", json=tx_payload("BAL-REV", "200.00", external_ref="BASE"), headers=h)
    r_target = tc.post("/v1/transactions", json=tx_payload("BAL-REV", "500.00", external_ref="TARGET"), headers=h)
    tx_id = r_target.json()["id"]

    # Confirm balance is 700
    r = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    assert Decimal(r.json()[0]["balance"]) == Decimal("700.00")

    # Reverse
    r_rev = tc.post(f"/v1/transactions/{tx_id}/reverse", json={}, headers=h)
    assert r_rev.status_code == 201
    assert r_rev.json()["type"] == "REVERSAL"

    # Balance should be back to 200
    r2 = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    assert Decimal(r2.json()[0]["balance"]) == Decimal("200.00")


def test_cannot_reverse_twice(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    r_tx = tc.post("/v1/transactions", json=tx_payload(external_ref="DR-001"), headers=h)
    tx_id = r_tx.json()["id"]

    tc.post(f"/v1/transactions/{tx_id}/reverse", json={}, headers=h)
    r2 = tc.post(f"/v1/transactions/{tx_id}/reverse", json={}, headers=h)
    assert r2.status_code == 409


def test_multi_currency_balances(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = _register(tc, h, "MULTI-CCY")

    tc.post("/v1/transactions", json=tx_payload("MULTI-CCY", "1000.00", currency="USD", external_ref="MC-USD"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("MULTI-CCY", "2000.00", currency="EUR", external_ref="MC-EUR"), headers=h)

    r = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    bals = {b["currency"]: Decimal(b["balance"]) for b in r.json()}
    assert bals["USD"] == Decimal("1000.00")
    assert bals["EUR"] == Decimal("2000.00")


def test_fee_decreases_balance(setup):
    _, tc, (_, _, advisor, _), _ = setup
    h = {"X-API-Key": advisor}
    cid = _register(tc, h, "FEE-TEST")

    tc.post("/v1/transactions", json=tx_payload("FEE-TEST", "1000.00", "DEPOSIT", external_ref="FEE-D1"), headers=h)
    tc.post("/v1/transactions", json=tx_payload("FEE-TEST", "50.00", "FEE", external_ref="FEE-F1"), headers=h)

    r = tc.get(f"/v1/clients/{cid}/balance", headers=h)
    assert Decimal(r.json()[0]["balance"]) == Decimal("950.00")
