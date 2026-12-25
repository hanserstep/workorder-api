from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app
from scripts.demo import login
from scripts.seed_demo import seed_demo

PASSWORD = "local-test-password"


@pytest.fixture
def app(tmp_path):
    return create_app(f"sqlite:///{tmp_path / 'workorders.db'}")


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        seed_demo(app.state.engine, PASSWORD)
        yield test_client


def auth(client, username="reporter"):
    return login(client, username, PASSWORD)


def create_ticket(client, headers, *, asset_id=1, title="测试工单"):
    response = client.post(
        "/tickets", headers=headers, json={"asset_id": asset_id, "title": title}
    )
    assert response.status_code == 201
    return response.json()


def transition(client, headers, ticket_id, action, *, note=""):
    return client.post(
        f"/tickets/{ticket_id}/transitions", headers=headers, json={"action": action, "note": note}
    )


def test_authentication_rejects_missing_expired_and_invalid_credentials(app, client):
    assert client.get("/tickets").status_code == 401
    assert client.post(
        "/auth/token", json={"username": "reporter", "password": "wrong"}
    ).status_code == 401
    expired = jwt.encode(
        {"sub": "1", "exp": datetime.now(UTC) - timedelta(minutes=1)},
        app.state.jwt_secret,
        algorithm="HS256",
    )
    assert client.get("/tickets", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_ticket_lifecycle_and_history(client):
    reporter, agent = auth(client), auth(client, "agent")
    created = create_ticket(client, reporter)
    ticket_id = created["id"]
    assert created["status"] == "open"
    claimed = transition(client, agent, ticket_id, "claim")
    assert claimed.status_code == 200
    assert claimed.json()["status"] == "in_progress"
    assert claimed.json()["assignee_id"] is not None
    resolved = transition(client, agent, ticket_id, "resolve", note="服务恢复")
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    closed = transition(client, reporter, ticket_id, "close")
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"

    events = client.get(f"/tickets/{ticket_id}/events", headers=reporter).json()
    assert [
        (event["action"], event["from_status"], event["to_status"])
        for event in events
    ] == [
        ("create", None, "open"),
        ("claim", "open", "in_progress"),
        ("resolve", "in_progress", "resolved"),
        ("close", "resolved", "closed"),
    ]
    assert events[2]["note"] == "服务恢复"
    assert events[1]["actor_id"] == claimed.json()["assignee_id"]


def test_role_and_ticket_ownership(client):
    reporter, other_reporter = auth(client), auth(client, "reporter2")
    agent, other_agent = auth(client, "agent"), auth(client, "agent2")
    ticket_id = create_ticket(client, reporter)["id"]
    assert client.get("/tickets", headers=other_reporter).json()["items"] == []
    assert client.get(f"/tickets/{ticket_id}", headers=other_reporter).status_code == 404
    assert client.get(f"/tickets/{ticket_id}/events", headers=other_reporter).status_code == 404
    assert transition(client, reporter, ticket_id, "claim").status_code == 403
    assert transition(client, agent, ticket_id, "claim").status_code == 200
    assert transition(client, other_agent, ticket_id, "resolve", note="尝试处理").status_code == 403
    assert transition(client, agent, ticket_id, "resolve", note="服务恢复").status_code == 200
    assert transition(client, agent, ticket_id, "close").status_code == 403
    assert transition(client, other_reporter, ticket_id, "close").status_code == 404


def test_invalid_input_and_transitions_do_not_add_events(client):
    reporter, agent = auth(client), auth(client, "agent")
    assert client.post(
        "/tickets", headers=reporter, json={"asset_id": 999, "title": "不存在的资产"}
    ).status_code == 404
    assert client.post(
        "/tickets", headers=reporter, json={"asset_id": 1, "title": "  "}
    ).status_code == 422
    ticket_id = create_ticket(client, reporter)["id"]
    assert transition(client, reporter, ticket_id, "close").status_code == 409
    assert transition(client, agent, ticket_id, "claim").status_code == 200
    assert transition(client, agent, ticket_id, "claim").status_code == 409
    assert transition(client, agent, ticket_id, "resolve", note="  ").status_code == 422
    assert len(client.get(f"/tickets/{ticket_id}/events", headers=reporter).json()) == 2


def test_filter_and_paginate(client):
    reporter, agent = auth(client), auth(client, "agent")
    oldest = create_ticket(client, reporter, title="工单 1")
    latest = create_ticket(client, reporter, title="工单 2")
    create_ticket(client, reporter, asset_id=2, title="另一项资产")
    in_progress = create_ticket(client, reporter, title="已领取")
    assert transition(client, agent, in_progress["id"], "claim").status_code == 200

    query = {"asset_id": 1, "status": "open", "limit": 1}
    response = client.get("/tickets", headers=agent, params=query)
    second_page = client.get("/tickets", headers=agent, params={**query, "offset": 1})
    assert response.status_code == second_page.status_code == 200
    assert response.json()["total"] == second_page.json()["total"] == 2
    assert response.json()["items"] == [latest]
    assert second_page.json()["items"] == [oldest]


def test_two_agents_claim_only_once(client):
    reporter = auth(client)
    agents = [auth(client, "agent"), auth(client, "agent2")]
    ticket_id = create_ticket(client, reporter)["id"]
    ready = Barrier(2, timeout=10)

    def claim(headers):
        ready.wait()
        return transition(client, headers, ticket_id, "claim")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, agents))
    assert sorted(result.status_code for result in results) == [200, 409]
    events = client.get(f"/tickets/{ticket_id}/events", headers=reporter).json()
    assert [event["action"] for event in events] == ["create", "claim"]


def test_transition_rolls_back_if_event_write_fails(app):
    with TestClient(app, raise_server_exceptions=False) as client:
        seed_demo(app.state.engine, PASSWORD)
        reporter, agent = auth(client), auth(client, "agent")
        ticket_id = create_ticket(client, reporter)["id"]
        with app.state.engine.begin() as connection:
            connection.execute(text(
                "CREATE TRIGGER reject_claim_event BEFORE INSERT ON ticket_events "
                "WHEN NEW.action = 'claim' BEGIN SELECT RAISE(ABORT, 'test failure'); END"
            ))

        assert transition(client, agent, ticket_id, "claim").status_code == 500
        path = f"/tickets/{ticket_id}"
        persisted = client.get(path, headers=reporter).json()
        assert persisted["status"] == "open"
        assert persisted["assignee_id"] is None
        assert len(client.get(f"{path}/events", headers=reporter).json()) == 1


def test_ticket_persists_after_restart(app):
    with TestClient(app) as before:
        seed_demo(app.state.engine, PASSWORD)
        saved = create_ticket(before, auth(before))
    with TestClient(app) as after:
        response = after.get(f"/tickets/{saved['id']}", headers=auth(after))
        assert response.status_code == 200
        assert response.json() == saved
