from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp import FastMCP

from app.core.config import settings
from app.database.connection import SessionLocal
from app.services import appointment_service
from app.services.appointment_service import ServiceError

mcp = FastMCP("SmartMeet MCP", host=settings.mcp_host, port=settings.mcp_port)


def _auth_error() -> dict:
    return {"ok": False, "error": {"code": "unauthorized", "message": "Invalid MCP API key", "status_code": 401}}


def _verify_api_key(api_key: str | None) -> bool:
    if not api_key or not settings.mcp_api_key:
        return False
    return hmac.compare_digest(api_key, settings.mcp_api_key)


def _run_tool(actor_user_id: int, fn: Callable[..., dict], **kwargs: Any) -> dict:
    db = SessionLocal()
    try:
        result = fn(db, actor_user_id=actor_user_id, **kwargs)
        return {"ok": True, "result": result}
    except ServiceError as exc:
        return {"ok": False, "error": {"code": exc.code, "message": exc.message, "status_code": exc.status_code}}
    except Exception:
        return {"ok": False, "error": {"code": "internal_error", "message": "Tool execution failed"}}
    finally:
        db.close()


@mcp.tool()
def book_appointment(
    actor_user_id: int,
    title: str,
    date: str,
    start_time: str,
    end_time: str,
    participants: list[int] | None = None,
    timezone: str = "UTC",
    description: str | None = None,
    idempotency_key: str | None = None,
    api_key: str | None = None,
) -> dict:
    """Create an appointment. Times are local to the provided timezone."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(
        actor_user_id,
        appointment_service.create_appointment,
        title=title,
        description=description,
        date=date,
        start_time=start_time,
        end_time=end_time,
        timezone_name=timezone,
        participant_ids=participants or [],
        idempotency_key=idempotency_key,
    )


@mcp.tool()
def cancel_appointment(actor_user_id: int, appointment_id: int, reason: str | None = None, api_key: str | None = None) -> dict:
    """Cancel an appointment."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(actor_user_id, appointment_service.cancel_appointment, appointment_id=appointment_id, reason=reason)


@mcp.tool()
def reschedule_appointment(
    actor_user_id: int,
    appointment_id: int,
    new_date: str,
    new_start_time: str,
    new_end_time: str,
    timezone: str = "UTC",
    api_key: str | None = None,
) -> dict:
    """Reschedule an appointment."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(
        actor_user_id,
        appointment_service.reschedule_appointment,
        appointment_id=appointment_id,
        date=new_date,
        start_time=new_start_time,
        end_time=new_end_time,
        timezone_name=timezone,
    )


@mcp.tool()
def add_participant(
    actor_user_id: int,
    appointment_id: int,
    participant_id: int,
    role: str = "attendee",
    api_key: str | None = None,
) -> dict:
    """Add a participant to an appointment."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(
        actor_user_id,
        appointment_service.add_participant,
        appointment_id=appointment_id,
        participant_id=participant_id,
        role=role,
    )


@mcp.tool()
def remove_participant(actor_user_id: int, appointment_id: int, participant_id: int, api_key: str | None = None) -> dict:
    """Remove a participant from an appointment."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(
        actor_user_id,
        appointment_service.remove_participant,
        appointment_id=appointment_id,
        participant_id=participant_id,
    )


@mcp.tool()
def get_appointment(actor_user_id: int, appointment_id: int, api_key: str | None = None) -> dict:
    """Get appointment details."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(actor_user_id, appointment_service.get_appointment, appointment_id=appointment_id)


@mcp.tool()
def list_appointments(actor_user_id: int, status: str | None = None, api_key: str | None = None) -> dict:
    """List appointments for the actor."""
    if not _verify_api_key(api_key):
        return _auth_error()
    db = SessionLocal()
    try:
        items = appointment_service.list_appointments(db, actor_user_id=actor_user_id, status=status)
        return {"ok": True, "result": {"items": items}}
    except ServiceError as exc:
        return {"ok": False, "error": {"code": exc.code, "message": exc.message, "status_code": exc.status_code}}
    finally:
        db.close()


@mcp.tool()
def check_availability(
    actor_user_id: int,
    participant_ids: list[int],
    date: str,
    start_time: str,
    end_time: str,
    timezone: str = "UTC",
    api_key: str | None = None,
) -> dict:
    """Check availability for participants in a proposed time window."""
    if not _verify_api_key(api_key):
        return _auth_error()
    return _run_tool(
        actor_user_id,
        appointment_service.check_availability,
        participant_ids=participant_ids,
        date=date,
        start_time=start_time,
        end_time=end_time,
        timezone_name=timezone,
    )


if __name__ == "__main__":
    if settings.app_env.lower() == "production" and len(settings.mcp_api_key) < 32:
        raise RuntimeError("MCP_API_KEY must be configured with at least 32 characters in production")
    mcp.run(transport="sse")
