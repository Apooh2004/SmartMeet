from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.database.connection import Base, engine
from app.main import app


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


API_HEADERS = {}


def auth(user_id: int):
    return {"X-User-Id": str(user_id)}


def create_user(client, name, email, password="password123"):
    r = client.post("/api/auth/register", json={"name": name, "email": email, "password": password}, headers=API_HEADERS)
    assert r.status_code == 201, r.text
    return r.json()


def tomorrow():
    return (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


def test_auth_login_and_jwt(client):
    user = create_user(client, "Alice", "alice@example.com")
    bad = client.post("/api/auth/login", json={"email": user["email"], "password": "wrong"}, headers=API_HEADERS)
    assert bad.status_code == 401
    login = client.post("/api/auth/login", json={"email": user["email"], "password": "password123"}, headers=API_HEADERS)
    assert login.status_code == 200
    token = login.json()["access_token"]

    r = client.post(
        "/api/appointments",
        headers={**API_HEADERS, "Authorization": f"Bearer {token}"},
        json={
            "title": "JWT meeting",
            "date": tomorrow(),
            "start_time": "09:00",
            "end_time": "09:30",
            "timezone": "UTC",
            "participant_ids": [],
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["organizer_id"] == user["id"]


def test_protected_route_requires_user_authentication(client):
    r = client.get("/api/users")
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "unauthorized"


def test_validation_error_shape(client):
    r = client.post("/api/auth/register", json={"name": "x"}, headers=API_HEADERS)
    assert r.status_code == 422
    body = r.json()["detail"]
    assert body["code"] == "validation_error"
    assert any(e["field"] for e in body["details"])


def test_unknown_user_header_rejected(client):
    r = client.get("/api/appointments", headers=auth(9999))
    assert r.status_code == 401


def test_user_id_header_disabled_outside_development(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    response = client.get("/api/appointments", headers={"X-User-Id": "1"})
    assert response.status_code == 401
    assert response.json()["detail"]["message"] == "X-User-Id is disabled"
