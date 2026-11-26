"""
test_isolation.py — Multi-tenant isolation tests.
"""
from tests.conftest import tx_payload


def test_firm_cannot_read_other_firms_client(setup):
    """Firm B's client ID returns 404 when queried by Firm A."""
    _, tc, (_, admin_a, advisor_a, _), (_, admin_b) = setup

    r = tc.post("/v1/clients", json={"external_ref": "SECRET"}, headers={"X-API-Key": admin_b})
    assert r.status_code == 201
    client_b_id = r.json()["id"]

    r2 = tc.get(f"/v1/clients/{client_b_id}", headers={"X-API-Key": advisor_a})
    assert r2.status_code == 404


def test_firm_cannot_reverse_other_firms_transaction(setup):
    _, tc, (_, admin_a, advisor_a, _), (_, admin_b) = setup

    # Create tx under firm B
    r_tx = tc.post("/v1/transactions",
                   json=tx_payload(client_ref="B-CLIENT", external_ref="B-TX"),
                   headers={"X-API-Key": admin_b})
    assert r_tx.status_code == 201
    tx_id = r_tx.json()["id"]

    # Firm A tries to reverse it
    r_rev = tc.post(f"/v1/transactions/{tx_id}/reverse", json={}, headers={"X-API-Key": advisor_a})
    assert r_rev.status_code == 404


def test_audit_scoped_to_firm(setup):
    _, tc, (firm_a_id, admin_a, _, _), (firm_b_id, admin_b) = setup

    tc.post("/v1/clients", json={"external_ref": "C1"}, headers={"X-API-Key": admin_a})
    tc.post("/v1/clients", json={"external_ref": "C2"}, headers={"X-API-Key": admin_b})

    r = tc.get("/v1/audit", headers={"X-API-Key": admin_a})
    assert r.status_code == 200
    for log in r.json():
        assert log["firm_id"] == firm_a_id, "Firm A should not see Firm B audit entries"


def test_support_can_read_balance_not_ledger(setup):
    _, tc, (_, _, advisor, support), _ = setup
    h_adv = {"X-API-Key": advisor}
    h_sup = {"X-API-Key": support}

    r_c = tc.post("/v1/clients", json={"external_ref": "SUP-TEST"}, headers=h_adv)
    cid = r_c.json()["id"]
    tc.post("/v1/transactions", json=tx_payload("SUP-TEST"), headers=h_adv)

    # Support can read balance
    r_bal = tc.get(f"/v1/clients/{cid}/balance", headers=h_sup)
    assert r_bal.status_code == 200

    # Support CANNOT read ledger (transaction detail)
    r_ledger = tc.get(f"/v1/clients/{cid}/ledger", headers=h_sup)
    assert r_ledger.status_code == 403


def test_support_cannot_access_audit(setup):
    _, tc, (_, _, _, support), _ = setup
    r = tc.get("/v1/audit", headers={"X-API-Key": support})
    assert r.status_code == 403


def test_advisor_cannot_access_audit(setup):
    _, tc, (_, _, advisor, _), _ = setup
    r = tc.get("/v1/audit", headers={"X-API-Key": advisor})
    assert r.status_code == 403
