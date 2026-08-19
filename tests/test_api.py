"""HTTP-level tests. The planner is stubbed, so no Claude calls are made."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from wfa.connectors.simulation import BACKEND

EMAIL_PLAN = {
    "blocked_reason": "",
    "steps": [
        {
            "connector": "crm",
            "action": "find_account",
            "params": {"query": "Northwind"},
            "rationale": "resolve the owner",
        },
        {
            "connector": "email",
            "action": "send_email",
            "params": {
                "to": "{{step_1.accounts.0.owner}}",
                "subject": "Your open tickets",
                "body": "You have open tickets.",
            },
            "rationale": "notify the owner",
        },
    ],
}


class StubLLM:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def structured(self, **kwargs) -> dict:
        return EMAIL_PLAN


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(
        "wfa.config.settings", type(__import__("wfa.config", fromlist=["settings"]).settings)(
            database_url=f"sqlite+aiosqlite:///{db_path}"
        ),
        raising=False,
    )
    # Reset the module-level engine/factory so the new URL is picked up.
    import wfa.db.session as db_session

    db_session._engine = None
    db_session._factory = None
    monkeypatch.setattr(db_session.settings, "database_url", f"sqlite+aiosqlite:///{db_path}")

    monkeypatch.setattr("wfa.agent.runner.LLM", StubLLM)
    monkeypatch.setattr("wfa.agent.planner.LLM", StubLLM)

    from wfa.api.main import app

    with TestClient(app) as c:
        yield c

    db_session._engine = None
    db_session._factory = None


def test_health_and_readiness(client):
    assert client.get("/healthz").json()["status"] == "ok"
    body = client.get("/readyz").json()
    assert body["status"] == "ready"
    assert body["connectors"]["email"] == "simulated"


def test_run_parks_at_approval_and_is_visible_in_the_queue(client):
    created = client.post(
        "/runs",
        json={
            "goal": "email the account owner",
            "requested_by": "csm@example.com",
            "autostart": False,
        },
    )
    assert created.status_code == 201
    run_id = created.json()["id"]

    client.post(f"/runs/{run_id}/plan")
    run = client.post(f"/runs/{run_id}/advance").json()

    assert run["status"] == "awaiting_approval"
    assert run["pending_approval"] is not None
    assert BACKEND.sent == []

    queue = client.get("/approvals").json()
    assert len(queue) == 1
    assert "dana@example.com" in queue[0]["summary"]


def test_approving_over_http_completes_the_run(client):
    run_id = client.post(
        "/runs",
        json={"goal": "email the owner", "requested_by": "csm@example.com", "autostart": False},
    ).json()["id"]
    client.post(f"/runs/{run_id}/plan")
    run = client.post(f"/runs/{run_id}/advance").json()

    approval_id = run["pending_approval"]["id"]
    decided = client.post(
        f"/approvals/{approval_id}/decide",
        json={"approved": True, "decided_by": "lead@example.com"},
    )
    assert decided.status_code == 200
    assert decided.json()["decision"] == "approved"

    run = client.post(f"/runs/{run_id}/advance").json()
    assert run["status"] == "succeeded"
    assert len(BACKEND.sent) == 1


def test_deciding_the_same_approval_twice_is_a_conflict(client):
    run_id = client.post(
        "/runs",
        json={"goal": "email the owner", "requested_by": "x@example.com", "autostart": False},
    ).json()["id"]
    client.post(f"/runs/{run_id}/plan")
    approval_id = client.post(f"/runs/{run_id}/advance").json()["pending_approval"]["id"]

    client.post(
        f"/approvals/{approval_id}/decide",
        json={"approved": True, "decided_by": "a@example.com"},
    )
    second = client.post(
        f"/approvals/{approval_id}/decide",
        json={"approved": False, "decided_by": "b@example.com"},
    )
    assert second.status_code == 409


def test_audit_trail_is_exposed(client):
    run_id = client.post(
        "/runs",
        json={"goal": "email the owner", "requested_by": "x@example.com", "autostart": False},
    ).json()["id"]
    client.post(f"/runs/{run_id}/plan")
    client.post(f"/runs/{run_id}/advance")

    events = client.get(f"/runs/{run_id}/audit").json()
    kinds = {e["kind"] for e in events}
    assert {"run.created", "run.planned", "approval.requested"} <= kinds


def test_unknown_run_is_404(client):
    assert client.get("/runs/does-not-exist").status_code == 404
