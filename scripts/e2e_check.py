from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings
from app.mcp.client import MCPClientError, call_mcp_tool


def log(name: str, ok: bool, detail: object = "") -> None:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def body(response: httpx.Response) -> dict:
    try:
        return response.json()
    except ValueError:
        return {"raw": response.text}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SmartMeet end-to-end checks against a live stack")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--mcp-url", default="http://localhost:8001/sse")
    parser.add_argument("--skip-mcp", action="store_true")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    suffix = uuid4().hex[:8]
    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    headers = {"Content-Type": "application/json"}

    with httpx.Client(timeout=30.0) as client:
        health = client.get(f"{base}/health")
        log("health", health.status_code == 200, body(health))

        owner_email = f"owner-{suffix}@example.com"
        attendee_email = f"attendee-{suffix}@example.com"
        extra_email = f"extra-{suffix}@example.com"
        password = "password123"

        for email, name in [(owner_email, "E2E Owner"), (attendee_email, "E2E Attendee"), (extra_email, "E2E Extra")]:
            response = client.post(
                f"{base}/api/auth/register",
                headers=headers,
                json={"name": name, "email": email, "password": password},
            )
            log(f"register {email}", response.status_code == 201, body(response).get("detail", ""))

        login = client.post(
            f"{base}/api/auth/login",
            headers=headers,
            json={"email": owner_email, "password": password},
        )
        log("login", login.status_code == 200, body(login).get("detail", ""))
        auth = {**headers, "Authorization": f"Bearer {body(login)['access_token']}"}

        users = body(client.get(f"{base}/api/users", headers=auth))
        owner = next(u for u in users if u["email"] == owner_email)
        attendee = next(u for u in users if u["email"] == attendee_email)
        extra = next(u for u in users if u["email"] == extra_email)

        unauth = client.get(f"{base}/api/users")
        log("unauthenticated request rejected", unauth.status_code == 401, unauth.status_code)

        payload = {
            "title": "E2E planning",
            "description": "Created by e2e_check",
            "date": tomorrow,
            "start_time": "10:00",
            "end_time": "10:30",
            "timezone": "UTC",
            "participant_ids": [attendee["id"]],
        }
        created = client.post(
            f"{base}/api/appointments",
            headers={**auth, "Idempotency-Key": f"e2e-{suffix}"},
            json=payload,
        )
        log("create appointment", created.status_code == 201, body(created).get("detail", ""))
        appointment = body(created)

        repeated = client.post(
            f"{base}/api/appointments",
            headers={**auth, "Idempotency-Key": f"e2e-{suffix}"},
            json=payload,
        )
        log(
            "idempotent replay",
            repeated.status_code == 201 and body(repeated)["id"] == appointment["id"],
        )

        conflict = client.post(
            f"{base}/api/appointments",
            headers=auth,
            json={**payload, "title": "E2E conflict", "start_time": "10:15", "end_time": "10:45"},
        )
        log("conflict rejected", conflict.status_code == 409, body(conflict).get("detail", ""))

        availability = client.post(
            f"{base}/api/appointments/availability/check",
            headers=auth,
            json={
                "date": tomorrow,
                "start_time": "10:15",
                "end_time": "10:45",
                "timezone": "UTC",
                "participant_ids": [attendee["id"]],
            },
        )
        availability_body = body(availability)
        log(
            "availability reports busy",
            availability.status_code == 200 and availability_body.get("available") is False,
            availability_body.get("conflicts"),
        )

        listing = client.get(f"{base}/api/appointments", headers=auth)
        log("list appointments", listing.status_code == 200 and any(a["id"] == appointment["id"] for a in body(listing)["items"]))

        added = client.post(
            f"{base}/api/appointments/{appointment['id']}/participants",
            headers=auth,
            json={"participant_id": extra["id"]},
        )
        log("add participant", added.status_code == 201 or added.status_code == 200, body(added).get("detail", ""))

        removed = client.delete(f"{base}/api/appointments/{appointment['id']}/participants/{extra['id']}", headers=auth)
        log("remove participant", removed.status_code in (200, 204), removed.status_code)

        rescheduled = client.patch(
            f"{base}/api/appointments/{appointment['id']}",
            headers=auth,
            json={"date": tomorrow, "start_time": "11:00", "end_time": "11:30", "timezone": "UTC"},
        )
        log("reschedule appointment", rescheduled.status_code == 200, body(rescheduled).get("detail", ""))

        injection_title = "'; DROP TABLE appointments; --"
        injection = client.post(
            f"{base}/api/appointments",
            headers=auth,
            json={**payload, "title": injection_title, "start_time": "13:00", "end_time": "13:30"},
        )
        after_injection = client.get(f"{base}/api/appointments", headers=auth)
        log(
            "sql injection string is inert",
            injection.status_code == 201
            and body(injection).get("title") == injection_title
            and after_injection.status_code == 200,
        )

        too_long = client.post(
            f"{base}/api/appointments",
            headers=auth,
            json={**payload, "title": "E2E too long", "start_time": "14:00", "end_time": "23:00"},
        )
        log("duration limit rejected", too_long.status_code == 422, body(too_long).get("detail", ""))

        conversation = client.post(f"{base}/api/conversations", headers=auth)
        log("create conversation", conversation.status_code == 201, body(conversation).get("detail", ""))
        conversation_id = body(conversation)["id"]

        listing_message = client.post(
            f"{base}/api/conversations/{conversation_id}/messages",
            headers=auth,
            json={"content": "show my appointments"},
        )
        listing_result = body(listing_message)
        log(
            "agent list appointments",
            listing_message.status_code == 200 and listing_result.get("tool_used") == "list_appointments",
            listing_result.get("reply"),
        )

        agent_date = tomorrow
        booking_message = client.post(
            f"{base}/api/conversations/{conversation_id}/messages",
            headers=auth,
            json={"content": f"Schedule E2E agent sync on {agent_date} at 18:00 for 30 minutes"},
        )
        log("agent booking prompt", booking_message.status_code == 200, body(booking_message).get("reply"))
        confirmation = client.post(
            f"{base}/api/conversations/{conversation_id}/messages",
            headers=auth,
            json={"content": "yes"},
        )
        confirmation_result = body(confirmation)
        log(
            "agent book appointment",
            confirmation.status_code == 200
            and confirmation_result.get("tool_used") == "book_appointment"
            and confirmation_result.get("tool_result", {}).get("status") == "scheduled",
            confirmation_result.get("reply"),
        )

        logs = client.get(f"{base}/api/logs?limit=20", headers=auth)
        log_data = body(logs)
        log(
            "audit and agent logs",
            logs.status_code == 200
            and any(item["action"] == "appointment.create" for item in log_data.get("audit", []))
            and any(item["tool_name"] == "book_appointment" for item in log_data.get("agent", [])),
        )

        frontend = client.get(f"{base}/")
        log("frontend served", frontend.status_code == 200 and "SmartMeet" in frontend.text)

        cancellation = client.delete(f"{base}/api/appointments/{appointment['id']}", headers=auth)
        log("cancel appointment", cancellation.status_code == 200, body(cancellation).get("detail", ""))

    if not args.skip_mcp:
        settings.mcp_server_url = args.mcp_url
        mcp_api_key = os.environ.get("SMARTMEET_MCP_API_KEY", settings.mcp_api_key)
        try:
            mcp_result = call_mcp_tool(
                "list_appointments",
                {"actor_user_id": owner["id"], "api_key": mcp_api_key},
            )
            log("mcp list appointments", mcp_result.get("ok") is True, mcp_result.get("error", ""))
            mcp_unauth = call_mcp_tool(
                "list_appointments",
                {"actor_user_id": owner["id"], "api_key": "invalid-test-key"},
            )
            log("mcp key rejected", mcp_unauth.get("error", {}).get("code") == "unauthorized")
        except MCPClientError as exc:
            log("mcp tools", False, exc)

    print("E2E checks completed.")


if __name__ == "__main__":
    main()
