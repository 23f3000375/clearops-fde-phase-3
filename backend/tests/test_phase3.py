"""Granular automated pytest suite for ClearOps Phase 3 Enterprise Integration."""

from __future__ import annotations

import os
import tempfile
from typing import Dict

import pytest

_TMP_DB = tempfile.NamedTemporaryFile(suffix="_clearops_p3_suite.db", delete=False)
_TMP_DB.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_DB.name}"
os.environ["WEBHOOK_BACKOFF_BASE_SECONDS"] = "0.02"
os.environ["DEMO_MODE"] = "true"

from fastapi.testclient import TestClient  # noqa: E402
from app.integrations import compute_hmac_sha256_signature  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, email: str, password: str = "demo123") -> Dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_01_health_and_seeded_users(client: TestClient) -> None:
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["database_backend"] == "sqlite"

    for email, expected_role in [
        ("submitter@clearops.dev", "SUBMITTER"),
        ("approver@clearops.dev", "APPROVER"),
        ("admin@clearops.dev", "ADMIN"),
    ]:
        hdr = _login(client, email)
        me = client.get("/api/v1/auth/me", headers=hdr)
        assert me.status_code == 200
        assert me.json()["role"] == expected_role


def test_02_jwt_register_and_invalid_credentials(client: TestClient) -> None:
    bad = client.post("/api/v1/auth/login", json={"email": "admin@clearops.dev", "password": "wrong"})
    assert bad.status_code == 401

    unauth = client.get("/api/v1/invoices")
    assert unauth.status_code == 401

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "agency.submitter@clearops.dev",
            "full_name": "Agency Submitter",
            "password": "password123",
            "role": "SUBMITTER",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["user"]["role"] == "SUBMITTER"


def test_03_idempotency_key_prevents_duplicates(client: TestClient) -> None:
    sub_hdr = _login(client, "submitter@clearops.dev")
    hdr = {**sub_hdr, "Idempotency-Key": "idem-unique-2026-xyz"}

    r1 = client.post("/api/v1/invoices/extract", data={"sample_id": "sample_math_mismatch"}, headers=hdr)
    assert r1.status_code == 200
    first = r1.json()
    assert first["idempotent_replay"] is False

    r2 = client.post("/api/v1/invoices/extract", data={"sample_id": "sample_math_mismatch"}, headers=hdr)
    assert r2.status_code == 200
    second = r2.json()
    assert second["id"] == first["id"]
    assert second["idempotent_replay"] is True


def test_04_submitter_row_level_isolation(client: TestClient) -> None:
    sub_hdr = _login(client, "submitter@clearops.dev")
    app_hdr = _login(client, "approver@clearops.dev")

    sub_rows = client.get("/api/v1/invoices", headers=sub_hdr).json()
    app_rows = client.get("/api/v1/invoices", headers=app_hdr).json()

    assert len(sub_rows) >= 1
    assert all(r["submitter_email"] == "submitter@clearops.dev" for r in sub_rows)
    assert any(r["submitter_email"] != "submitter@clearops.dev" for r in app_rows)


def test_05_rbac_route_guards_enforce_403(client: TestClient) -> None:
    sub_hdr = _login(client, "submitter@clearops.dev")
    app_hdr = _login(client, "approver@clearops.dev")

    # Create a NEEDS_REVIEW invoice
    inv = client.post(
        "/api/v1/invoices/extract",
        data={"sample_id": "sample_missing_gstin"},
        headers=sub_hdr,
    ).json()

    # Submitter cannot decide on invoices
    res_dec = client.post(
        f"/api/v1/invoices/{inv['id']}/decision",
        json={"decision": "APPROVE", "comment": "Self approve attempt"},
        headers=sub_hdr,
    )
    assert res_dec.status_code == 403

    # Submitter cannot access webhook endpoints or deliveries
    assert client.get("/api/v1/webhooks", headers=sub_hdr).status_code == 403
    assert client.get("/api/v1/webhooks/deliveries", headers=sub_hdr).status_code == 403

    # Approver can read deliveries (200) but cannot create/list webhook secrets (403)
    assert client.get("/api/v1/webhooks/deliveries", headers=app_hdr).status_code == 200
    assert client.get("/api/v1/webhooks", headers=app_hdr).status_code == 403


def test_06_hitl_approval_requires_comment_and_dispatches_webhook(client: TestClient) -> None:
    sub_hdr = _login(client, "submitter@clearops.dev")
    app_hdr = _login(client, "approver@clearops.dev")

    inv = client.post(
        "/api/v1/invoices/extract",
        data={"sample_id": "sample_math_mismatch"},
        headers=sub_hdr,
    ).json()
    assert inv["status"] == "NEEDS_REVIEW"

    # Too-short comment (< 3 chars) rejected with 422
    short_c = client.post(
        f"/api/v1/invoices/{inv['id']}/decision",
        json={"decision": "APPROVE", "comment": "ok"},
        headers=app_hdr,
    )
    assert short_c.status_code == 422

    # Valid approval comment transitions to APPROVED & triggers webhook
    good_c = client.post(
        f"/api/v1/invoices/{inv['id']}/decision",
        json={"decision": "APPROVE", "comment": "Credit note #CN-44 reconciles Rs 2,500 subtotal gap."},
        headers=app_hdr,
    )
    assert good_c.status_code == 200
    assert good_c.json()["status"] == "APPROVED"

    # Duplicate decision returns 409 Conflict
    dup_c = client.post(
        f"/api/v1/invoices/{inv['id']}/decision",
        json={"decision": "REJECT", "comment": "Too late"},
        headers=app_hdr,
    )
    assert dup_c.status_code == 409


def test_07_audit_trail_chronology_and_ownership_guard(client: TestClient) -> None:
    sub_hdr = _login(client, "submitter@clearops.dev")
    adm_hdr = _login(client, "admin@clearops.dev")

    # Admin submits an AUTO_APPROVE invoice
    adm_inv = client.post(
        "/api/v1/invoices/extract",
        data={"sample_id": "sample_clean_gst"},
        headers=adm_hdr,
    ).json()
    assert adm_inv["status"] == "AUTO_APPROVED"

    # Submitter cannot inspect Admin's invoice audit log -> 403
    assert client.get(f"/api/v1/invoices/{adm_inv['id']}/audit", headers=sub_hdr).status_code == 403

    # Admin sees full audit sequence including WEBHOOK_DISPATCHED
    logs = client.get(f"/api/v1/invoices/{adm_inv['id']}/audit", headers=adm_hdr).json()
    actions = [lg["action"] for lg in logs]
    assert actions[0] == "INVOICE_SUBMITTED"
    assert "INVOICE_APPROVED" in actions
    assert "WEBHOOK_DISPATCHED" in actions


def test_08_mock_erp_hmac_sha256_verification(client: TestClient) -> None:
    tampered = client.post(
        "/api/v1/mock-erp/receive",
        content=b'{"event":"invoice.approved"}',
        headers={"X-ClearOps-Signature": "sha256=000000000000"},
    )
    assert tampered.status_code == 401

    raw = b'{"event":"invoice.approved","invoice_id":99}'
    sig = compute_hmac_sha256_signature("whsec_clearops_mock_erp_hmac_2026", raw)
    valid = client.post(
        "/api/v1/mock-erp/receive",
        content=raw,
        headers={"X-ClearOps-Signature": sig, "X-ClearOps-Event": "invoice.approved"},
    )
    assert valid.status_code == 200
    assert valid.json()["verified_hmac"] is True


def test_09_webhook_exponential_backoff_retries_on_outage(client: TestClient) -> None:
    adm_hdr = _login(client, "admin@clearops.dev")

    res = client.post("/api/v1/webhooks/test", json={"simulate_failure": True}, headers=adm_hdr)
    assert res.status_code == 200
    d = res.json()[0]
    assert d["status"] == "FAILED"
    assert d["attempt_count"] == 3
    assert d["http_status_code"] == 503
