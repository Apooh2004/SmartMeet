from __future__ import annotations

import os
from uuid import uuid4

import httpx

API = os.environ.get("SMARTMEET_API_URL", "http://localhost:8000").rstrip("/")


def main() -> None:
    suffix = uuid4().hex
    password = uuid4().hex + "Aa1!"
    with httpx.Client(timeout=20.0) as client:
        owner_response = client.post(
            f"{API}/api/auth/register",
            json={"name": "E2E Owner", "email": f"owner-{suffix}@example.com", "password": password},
        )
        owner_response.raise_for_status()
        attendee_response = client.post(
            f"{API}/api/auth/register",
            json={"name": "E2E Attendee", "email": f"attendee-{suffix}@example.com", "password": password},
        )
        attendee_response.raise_for_status()
        owner = owner_response.json()
        attendee = attendee_response.json()

        login = client.post(
            f"{API}/api/auth/login",
            json={"email": owner["email"], "password": password},
        )
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        conversation = client.post(f"{API}/api/conversations", headers=headers)
        conversation.raise_for_status()
        conversation_id = conversation.json()["id"]

        prompt = client.post(
            f"{API}/api/conversations/{conversation_id}/messages",
            headers=headers,
            json={"content": "Schedule project review with E2E Attendee tomorrow at 15:00 for 1 hour"},
        )
        prompt.raise_for_status()
        print("agent prompt:", prompt.json()["reply"])

        confirmation = client.post(
            f"{API}/api/conversations/{conversation_id}/messages",
            headers=headers,
            json={"content": "yes"},
        )
        confirmation.raise_for_status()
        result = confirmation.json()
        if result.get("tool_used") != "book_appointment":
            raise RuntimeError(f"Expected booking tool, got {result.get('tool_used')!r}")
        appointment = result.get("tool_result") or {}
        if appointment.get("status") != "scheduled":
            raise RuntimeError(f"Appointment was not scheduled: {appointment}")
        if not any(p["user_id"] == attendee["id"] for p in appointment.get("participants", [])):
            raise RuntimeError("The scheduled appointment is missing the attendee")

        listing = client.get(f"{API}/api/appointments", headers=headers)
        listing.raise_for_status()
        if not any(item["id"] == appointment["id"] for item in listing.json()["items"]):
            raise RuntimeError("The appointment was not found in the follow-up database-backed API query")

        print("agent booking:", "PASS")
        print("database-backed appointment listing:", "PASS")


if __name__ == "__main__":
    main()
