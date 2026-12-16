from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.database.connection import Base, engine
from app.main import app

HEADERS = {}


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def create_user(client):
    response = client.post(
        "/api/auth/register",
        headers=HEADERS,
        json={"name": "Alice", "email": "alice@example.com", "password": "password123"},
    )
    assert response.status_code == 201
    return response.json()


def auth(user_id):
    return {"X-User-Id": str(user_id)}


def future_date():
    return (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


def test_frontend_is_served(client):
    root = client.get("/")
    assert root.status_code == 200
    assert "SmartMeet" in root.text
    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "bookBtn" in js.text
    assert "apiKey" not in js.text
    assert "X-API-Key" not in js.text
    assert "id=\"apiKey\"" not in root.text


def test_idempotency_key_prevents_duplicate_booking(client):
    user = create_user(client)
    payload = {
        "title": "Idempotent meeting",
        "date": future_date(),
        "start_time": "10:00",
        "end_time": "10:30",
        "timezone": "UTC",
        "participant_ids": [],
    }
    first = client.post("/api/appointments", headers={**auth(user["id"]), "Idempotency-Key": "req-1"}, json=payload)
    second = client.post("/api/appointments", headers={**auth(user["id"]), "Idempotency-Key": "req-1"}, json=payload)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert client.get("/api/appointments", headers=auth(user["id"])).json()["total"] == 1


def test_logs_endpoint_returns_audit_and_agent_entries(client):
    user = create_user(client)
    client.post(
        "/api/appointments",
        headers=auth(user["id"]),
        json={
            "title": "Logged meeting",
            "date": future_date(),
            "start_time": "11:00",
            "end_time": "11:30",
            "timezone": "UTC",
            "participant_ids": [],
        },
    )
    conv = client.post("/api/conversations", headers=auth(user["id"])).json()
    client.post(
        f"/api/conversations/{conv['id']}/messages",
        headers=auth(user["id"]),
        json={"content": "show my appointments"},
    )
    logs = client.get("/api/logs", headers=auth(user["id"]))
    assert logs.status_code == 200
    assert any(log["action"] == "appointment.create" for log in logs.json()["audit"])
    assert any(log["tool_name"] == "list_appointments" for log in logs.json()["agent"])


def test_sql_injection_string_is_not_executed(client):
    user = create_user(client)
    payload = {
        "title": "'; DROP TABLE appointments; --",
        "date": future_date(),
        "start_time": "12:00",
        "end_time": "12:30",
        "timezone": "UTC",
        "participant_ids": [],
    }
    created = client.post("/api/appointments", headers=auth(user["id"]), json=payload)
    assert created.status_code == 201
    assert created.json()["title"] == payload["title"]
    assert client.get("/api/appointments", headers=auth(user["id"])).status_code == 200


def test_request_size_limit(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "max_request_bytes", 100)
    response = client.post(
        "/api/auth/register",
        headers=HEADERS,
        json={"name": "x" * 200, "email": "x@example.com", "password": "password123"},
    )
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "request_too_large"


def test_rate_limit(client, monkeypatch):
    from app.core.config import settings
    from app.core.middleware import _rate_buckets

    _rate_buckets.clear()
    user = create_user(client)
    monkeypatch.setattr(settings, "rate_limit_requests", 2)
    _rate_buckets.clear()
    auth_headers = auth(user["id"])
    first = client.get("/api/users", headers=auth_headers)
    second = client.get("/api/users", headers=auth_headers)
    third = client.get("/api/users", headers=auth_headers)
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429


def test_duration_limit(client, monkeypatch):
    from app.core.config import settings

    user = create_user(client)
    monkeypatch.setattr(settings, "max_duration_minutes", 30)
    response = client.post(
        "/api/appointments",
        headers=auth(user["id"]),
        json={
            "title": "Too long",
            "date": future_date(),
            "start_time": "10:00",
            "end_time": "12:00",
            "timezone": "UTC",
            "participant_ids": [],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "duration_exceeded"


def test_mcp_tools_reject_missing_or_wrong_api_key(client):
    from app.mcp import server as mcp_server

    user = create_user(client)
    payload = {
        "actor_user_id": user["id"],
        "title": "MCP meeting",
        "date": future_date(),
        "start_time": "09:00",
        "end_time": "09:30",
    }
    missing = mcp_server.book_appointment(**payload)
    wrong = mcp_server.book_appointment(**payload, api_key="wrong-key")
    assert missing["error"]["code"] == "unauthorized"
    assert wrong["error"]["code"] == "unauthorized"


def test_mcp_book_appointment_with_api_key(client):
    from app.mcp import server as mcp_server

    user = create_user(client)
    result = mcp_server.book_appointment(
        actor_user_id=user["id"],
        title="MCP meeting",
        date=future_date(),
        start_time="09:00",
        end_time="09:30",
        participants=[],
        api_key="test-key",
        idempotency_key="mcp-1",
    )
    assert result["ok"] is True
    assert result["result"]["status"] == "scheduled"
    repeat = mcp_server.book_appointment(
        actor_user_id=user["id"],
        title="MCP meeting",
        date=future_date(),
        start_time="09:00",
        end_time="09:30",
        participants=[],
        api_key="test-key",
        idempotency_key="mcp-1",
    )
    assert repeat["result"]["id"] == result["result"]["id"]
