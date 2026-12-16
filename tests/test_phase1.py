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


def auth(user_id: int):
    return {"X-User-Id": str(user_id)}


def create_user(client, name, email):
    r = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": "password123"},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_book_list_cancel_appointment_flow(client):
    u1 = create_user(client, "Alice", "alice@example.com")
    u2 = create_user(client, "Rahul", "rahul@example.com")

    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    payload = {
        "title": "Project Review",
        "description": "Discuss milestones",
        "date": tomorrow,
        "start_time": "15:00",
        "end_time": "16:00",
        "timezone": "UTC",
        "participant_ids": [u2["id"]],
    }
    r = client.post("/api/appointments", json=payload, headers=auth(u1["id"]))
    assert r.status_code == 201, r.text
    appt = r.json()
    assert appt["title"] == "Project Review"
    assert appt["status"] == "scheduled"
    assert any(p["user_id"] == u2["id"] for p in appt["participants"])

    r = client.get("/api/appointments", headers=auth(u2["id"]))
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == appt["id"]

    r = client.delete(f"/api/appointments/{appt['id']}", headers=auth(u1["id"]))
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"


def test_reschedule_and_manage_participants(client):
    organizer = create_user(client, "Alice", "alice@example.com")
    first_participant = create_user(client, "Bob", "bob@example.com")
    second_participant = create_user(client, "Carol", "carol@example.com")
    day = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    payload = {
        "title": "Project Review",
        "date": day,
        "start_time": "15:00",
        "end_time": "16:00",
        "timezone": "UTC",
        "participant_ids": [first_participant["id"]],
    }
    response = client.post("/api/appointments", json=payload, headers=auth(organizer["id"]))
    assert response.status_code == 201, response.text
    appointment_id = response.json()["id"]

    next_day = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    response = client.patch(
        f"/api/appointments/{appointment_id}",
        json={"date": next_day, "start_time": "16:00", "end_time": "17:00", "timezone": "UTC"},
        headers=auth(organizer["id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["start_datetime"].startswith(next_day)

    response = client.post(
        f"/api/appointments/{appointment_id}/participants",
        json={"participant_id": second_participant["id"]},
        headers=auth(organizer["id"]),
    )
    assert response.status_code == 200, response.text
    assert {p["user_id"] for p in response.json()["participants"]} == {
        organizer["id"], first_participant["id"], second_participant["id"]
    }

    response = client.delete(
        f"/api/appointments/{appointment_id}/participants/{first_participant['id']}",
        headers=auth(organizer["id"]),
    )
    assert response.status_code == 200, response.text
    assert {p["user_id"] for p in response.json()["participants"]} == {
        organizer["id"], second_participant["id"]
    }


def test_conflict_is_rejected(client):
    u1 = create_user(client, "Alice", "alice@example.com")
    u2 = create_user(client, "Bob", "bob@example.com")
    day = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
    payload = {
        "title": "A1",
        "date": day,
        "start_time": "10:00",
        "end_time": "11:00",
        "timezone": "UTC",
        "participant_ids": [u2["id"]],
    }
    r1 = client.post("/api/appointments", json=payload, headers=auth(u1["id"]))
    assert r1.status_code == 201
    payload["title"] = "A2"
    payload["start_time"] = "10:30"
    payload["end_time"] = "11:30"
    r2 = client.post("/api/appointments", json=payload, headers=auth(u1["id"]))
    assert r2.status_code == 409
    assert r2.json()["detail"]["code"] == "conflict"


def test_agent_multiturn_booking_flow(client):
    u1 = create_user(client, "Alice", "alice@example.com")
    u2 = create_user(client, "Rahul", "rahul@example.com")

    r = client.post("/api/conversations", headers=auth(u1["id"]))
    assert r.status_code == 201
    conv_id = r.json()["id"]

    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    msg1 = "Schedule project review meeting with Rahul tomorrow at 15:00 for 1 hour"
    r = client.post(f"/api/conversations/{conv_id}/messages", json={"content": msg1}, headers=auth(u1["id"]))
    assert r.status_code == 200
    body = r.json()
    # Agent should ask for confirmation (and may have inferred tomorrow); we confirm
    assert "confirm" in body["reply"].lower() or "date" in body["reply"].lower()

    # If date was ambiguous in parsing, provide it explicitly; then confirm.
    r = client.post(f"/api/conversations/{conv_id}/messages", json={"content": f"{tomorrow}"}, headers=auth(u1["id"]))
    assert r.status_code == 200
    r = client.post(f"/api/conversations/{conv_id}/messages", json={"content": "yes"}, headers=auth(u1["id"]))
    assert r.status_code == 200
    body = r.json()
    assert body["tool_used"] == "book_appointment"
    assert body["tool_result"]["status"] == "scheduled"

    # participant was resolved by name
    assert any(p["user_id"] == u2["id"] for p in body["tool_result"]["participants"])
