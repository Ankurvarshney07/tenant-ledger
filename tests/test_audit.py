"""
test_audit.py — Audit trail completeness tests.
"""
from tests.conftest import tx_payload


def test_creating_client_logs_audit(setup):
    _, tc, (_, admin, advisor, _), _ = setup
    h_adv = {"X-API-Key": advisor}
    h_adm = {"X-API-Key": admin}

    r = tc.post("/v1/clients", json={"external_ref": "AUDIT-C1"}, headers=h_adv)
    cid = r.json()["id"]

    r_audit = tc.get(f"/v1/audit?entity_type=client&entity_id={cid}", headers=h_adm)
    assert r_audit.status_code == 200
    logs = r_audit.json()
    assert len(logs) >= 1
    assert logs[0]["action"] == "CREATE_CLIENT"


def test_creating_transaction_logs_audit(setup):
    _, tc, (_, admin, advisor, _), _ = setup
    h_adv = {"X-API-Key": advisor}
    h_adm = {"X-API-Key": admin}

    r_tx = tc.post("/v1/transactions", json=tx_payload(external_ref="AUDIT-TX-001"), headers=h_adv)
    tx_id = r_tx.json()["id"]

    r_audit = tc.get(f"/v1/audit?entity_type=transaction&entity_id={tx_id}", headers=h_adm)
    actions = [l["action"] for l in r_audit.json()]
    assert "CREATE_TRANSACTION" in actions


def test_reversal_logs_audit(setup):
    _, tc, (_, admin, advisor, _), _ = setup
    h_adv = {"X-API-Key": advisor}
    h_adm = {"X-API-Key": admin}

    r_tx = tc.post("/v1/transactions", json=tx_payload(external_ref="AUDIT-REV-TX"), headers=h_adv)
    tx_id = r_tx.json()["id"]
    r_rev = tc.post(f"/v1/transactions/{tx_id}/reverse", json={}, headers=h_adv)
    rev_id = r_rev.json()["id"]

    r_audit = tc.get(f"/v1/audit?entity_type=transaction&entity_id={rev_id}", headers=h_adm)
    actions = [l["action"] for l in r_audit.json()]
    assert "CREATE_REVERSAL" in actions


def test_audit_requires_admin(setup):
    _, tc, (_, _, advisor, support), _ = setup
    for key in [advisor, support]:
        r = tc.get("/v1/audit", headers={"X-API-Key": key})
        assert r.status_code == 403


def test_audit_scoped_to_firm(setup):
    _, tc, (firm_a_id, admin_a, _, _), (firm_b_id, admin_b) = setup

    tc.post("/v1/clients", json={"external_ref": "B-AUDIT"}, headers={"X-API-Key": admin_b})

    r = tc.get("/v1/audit", headers={"X-API-Key": admin_a})
    for log in r.json():
        assert log["firm_id"] == firm_a_id
