from __future__ import annotations

from app.core.config import settings
from app.database.connection import SessionLocal
from app.mcp.client import MCPClientError, call_mcp_tool
from app.services import appointment_service
from app.services.appointment_service import ServiceError


def execute_tool(actor_user_id: int, tool_name: str, args: dict) -> dict:
    """Execute a tool through configured transport.

    local: call the shared service layer directly (fast/default for tests)
    remote: call the MCP server over SSE using the official MCP client
    """
    allowed = {
        "book_appointment", "cancel_appointment", "reschedule_appointment", "add_participant", "remove_participant",
        "get_appointment", "list_appointments", "check_availability",
    }
    if tool_name not in allowed:
        raise ServiceError("Unsupported tool", 400, "unsupported_tool")

    if settings.mcp_mode == "remote":
        remote_args = dict(args)
        remote_args["actor_user_id"] = actor_user_id
        remote_args["api_key"] = settings.mcp_api_key
        try:
            response = call_mcp_tool(tool_name, remote_args)
        except MCPClientError as exc:
            raise ServiceError(str(exc), 502, "mcp_unavailable") from exc
        if not response.get("ok", False):
            error = response.get("error", {})
            raise ServiceError(
                error.get("message", "MCP tool failed"),
                int(error.get("status_code", 500)),
                str(error.get("code", "mcp_tool_error")),
            )
        return response.get("result", {})

    return _local_dispatch(actor_user_id, tool_name, args)


def _local_dispatch(actor_user_id: int, tool_name: str, args: dict) -> dict:
    db = SessionLocal()
    try:
        if tool_name == "book_appointment":
            return appointment_service.create_appointment(
                db,
                actor_user_id=actor_user_id,
                title=args["title"],
                description=args.get("description"),
                date=args["date"],
                start_time=args["start_time"],
                end_time=args["end_time"],
                timezone_name=args.get("timezone", "UTC"),
                participant_ids=args.get("participant_ids", args.get("participants", [])),
                idempotency_key=args.get("idempotency_key"),
            )
        if tool_name == "cancel_appointment":
            return appointment_service.cancel_appointment(
                db,
                actor_user_id=actor_user_id,
                appointment_id=int(args["appointment_id"]),
                reason=args.get("reason"),
            )
        if tool_name == "reschedule_appointment":
            return appointment_service.reschedule_appointment(
                db,
                actor_user_id=actor_user_id,
                appointment_id=int(args["appointment_id"]),
                date=args["date"],
                start_time=args["start_time"],
                end_time=args["end_time"],
                timezone_name=args.get("timezone", "UTC"),
            )
        if tool_name == "add_participant":
            return appointment_service.add_participant(
                db,
                actor_user_id=actor_user_id,
                appointment_id=int(args["appointment_id"]),
                participant_id=int(args["participant_id"]),
                role=args.get("role", "attendee"),
            )
        if tool_name == "remove_participant":
            return appointment_service.remove_participant(
                db,
                actor_user_id=actor_user_id,
                appointment_id=int(args["appointment_id"]),
                participant_id=int(args["participant_id"]),
            )
        if tool_name == "get_appointment":
            return appointment_service.get_appointment(db, actor_user_id=actor_user_id, appointment_id=int(args["appointment_id"]))
        if tool_name == "list_appointments":
            return {"items": appointment_service.list_appointments(db, actor_user_id=actor_user_id, status=args.get("status"))}
        if tool_name == "check_availability":
            return appointment_service.check_availability(
                db,
                actor_user_id=actor_user_id,
                participant_ids=args.get("participant_ids", args.get("participants", [actor_user_id])),
                date=args["date"],
                start_time=args["start_time"],
                end_time=args["end_time"],
                timezone_name=args.get("timezone", "UTC"),
            )
        raise ServiceError("Unsupported tool", 400, "unsupported_tool")
    finally:
        db.close()
