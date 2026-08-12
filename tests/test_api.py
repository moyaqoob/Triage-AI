"""API-level tests against the FastAPI app."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from triage_ai.config import Settings
from triage_ai.main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    settings = Settings(
        app_env="dev",
        api_key="test-key",
        llm_enabled=False,
        remediation_dry_run=True,
        checkpoint_path=tmp_path / "checkpoints.db",
        ticket_store_path=tmp_path / "tickets.db",
    )
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def test_health(client: TestClient):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert "X-Request-Id" in r.headers


def test_low_ticket_flow(client: TestClient):
    r = client.post(
        "/v1/tickets",
        headers={"X-Api-Key": "test-key"},
        json={
            "description": "minor UI typo on settings page",
            "affected_service": "auth-api",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] in {"RESOLVED", "ESCALATED"}
    assert body["ticket_id"]


def test_high_ticket_hitl_and_idempotency(client: TestClient):
    payload = {
        "description": "checkout-api is down with 500s, customers can't pay",
        "affected_service": "checkout-api",
        "idempotency_key": "inc-42",
    }
    r1 = client.post("/v1/tickets", headers={"X-Api-Key": "test-key"}, json=payload)
    assert r1.status_code == 200
    assert r1.json()["status"] == "AWAITING_HUMAN"
    tid = r1.json()["ticket_id"]
    assert r1.json()["interrupt"]["proposed_action"]

    r2 = client.post("/v1/tickets", headers={"X-Api-Key": "test-key"}, json=payload)
    assert r2.json()["ticket_id"] == tid

    got = client.get(f"/v1/tickets/{tid}", headers={"X-Api-Key": "test-key"})
    assert got.status_code == 200
    assert got.json()["status"] == "AWAITING_HUMAN"

    decided = client.post(
        f"/v1/tickets/{tid}/decision",
        headers={"X-Api-Key": "test-key"},
        json={"decision": "approve", "actor": "yaqoob"},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "RESOLVED"
    assert decided.json()["resolution"]


def test_auth_required_in_non_open_ways(client: TestClient):
    # app_env=dev allows missing key; wrong key still fails
    r = client.post(
        "/v1/tickets",
        headers={"X-Api-Key": "wrong"},
        json={"description": "something broke badly outage", "affected_service": "checkout-api"},
    )
    assert r.status_code == 401
