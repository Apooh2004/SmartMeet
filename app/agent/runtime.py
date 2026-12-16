from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import LLMError, LLMToolSelector
from app.agent.tool_executor import execute_tool
from app.models.entities import (
    AgentLog,
    Conversation,
    Message,
    User,
)
from app.services.appointment_service import ServiceError


@dataclass
class ParsedIntent:
    intent: str
    args: dict[str, Any]
    missing: list[str]
    destructive: bool = False


class AgentRuntime:
    """
    Agent runtime:
    - rule-based NLU with optional LLM tool selection
    - executes tools through local service dispatch or remote MCP transport
    - supports multi-turn slot filling via conversation.state_json
    - logs tool execution to agent_logs
    """

    def __init__(self, db: Session):
        self.db = db
        self.llm_selector = LLMToolSelector()

    def handle_message(self, *, conversation: Conversation, actor_user_id: int, user_message: str) -> dict:
        state = self._load_state(conversation)
        text = user_message.strip()

        # Confirmation handling for destructive/pending actions
        if state.get("pending_action"):
            return self._handle_pending_confirmation(conversation, actor_user_id, text, state)

        llm_selection = None
        if self.llm_selector.enabled:
            try:
                history = self._load_history(conversation)
                llm_selection = self.llm_selector.select(user_message=text, history=history, state=state)
            except LLMError:
                llm_selection = None

        parsed = self._parse_intent(text, actor_user_id)
        if llm_selection and llm_selection.get("tool"):
            mapped = self._map_llm_selection(llm_selection, actor_user_id)
            if mapped:
                parsed = mapped
        if llm_selection and not llm_selection.get("tool") and llm_selection.get("message") and parsed.intent == "unknown":
            self._save_state(conversation, state)
            return {"reply": llm_selection["message"], "tool_used": None, "tool_result": None}

        state["last_intent"] = parsed.intent
        state["last_user_message"] = text
        # Merge newly extracted args
        merged_args = {**state.get("args", {}), **{k: v for k, v in parsed.args.items() if v not in (None, "", [])}}
        state["args"] = merged_args

        missing = self._compute_missing(parsed.intent, merged_args)
        if parsed.intent == "unknown":
            self._save_state(conversation, state)
            return {
                "reply": (
                    "I can help with booking, cancelling, rescheduling, listing appointments, checking availability, "
                    "and managing participants. Please tell me what you want to do."
                ),
                "tool_used": None,
                "tool_result": None,
            }

        if parsed.intent == "greet":
            self._save_state(conversation, state)
            return {"reply": "Hi. I can manage your appointments. What would you like to do?", "tool_used": None, "tool_result": None}

        if missing:
            state["pending_action"] = {"intent": parsed.intent, "args": merged_args, "awaiting": "slots"}
            self._save_state(conversation, state)
            return {
                "reply": self._missing_prompt(parsed.intent, missing, merged_args),
                "tool_used": None,
                "tool_result": {"missing": missing},
            }

        # Destructive/important actions require confirmation
        if parsed.intent in {"cancel_appointment", "reschedule_appointment", "remove_participant", "book_appointment"}:
            state["pending_action"] = {"intent": parsed.intent, "args": merged_args, "awaiting": "confirmation"}
            self._save_state(conversation, state)
            return {
                "reply": self._confirmation_prompt(parsed.intent, merged_args),
                "tool_used": None,
                "tool_result": {"pending_action": parsed.intent, "args": self._safe_args(merged_args)},
            }

        # Safe actions execute immediately
        return self._execute_intent(conversation, actor_user_id, parsed.intent, merged_args, state)

    def _handle_pending_confirmation(self, conversation: Conversation, actor_user_id: int, text: str, state: dict) -> dict:
        pending = state.get("pending_action", {})
        intent = pending.get("intent")
        args = {**pending.get("args", {}), **self._extract_slot_updates(text, intent, actor_user_id)}
        state["args"] = args

        if pending.get("awaiting") == "slots":
            missing = self._compute_missing(intent, args)
            if missing:
                pending["args"] = args
                state["pending_action"] = pending
                self._save_state(conversation, state)
                return {"reply": self._missing_prompt(intent, missing, args), "tool_used": None, "tool_result": {"missing": missing}}
            # slots filled; ask for confirmation if needed
            if intent in {"cancel_appointment", "reschedule_appointment", "remove_participant", "book_appointment"}:
                state["pending_action"] = {"intent": intent, "args": args, "awaiting": "confirmation"}
                self._save_state(conversation, state)
                return {"reply": self._confirmation_prompt(intent, args), "tool_used": None, "tool_result": {"pending_action": intent}}

        lowered = text.lower().strip()
        if lowered in {"yes", "y", "confirm", "ok", "sure", "please do"}:
            return self._execute_intent(conversation, actor_user_id, intent, args, state)
        if lowered in {"no", "n", "cancel", "stop", "never mind", "nevermind"}:
            state.pop("pending_action", None)
            # keep args for possible edits? clear to avoid accidental reuse
            state.pop("args", None)
            self._save_state(conversation, state)
            return {"reply": "Okay, I won't take that action.", "tool_used": None, "tool_result": {"cancelled": True}}

        # User may have provided a correction/details; re-check slots.
        missing = self._compute_missing(intent, args)
        if missing:
            state["pending_action"] = {"intent": intent, "args": args, "awaiting": "slots"}
            self._save_state(conversation, state)
            return {"reply": self._missing_prompt(intent, missing, args), "tool_used": None, "tool_result": {"missing": missing}}
        state["pending_action"] = {"intent": intent, "args": args, "awaiting": "confirmation"}
        self._save_state(conversation, state)
        return {
            "reply": "I updated the details. " + self._confirmation_prompt(intent, args),
            "tool_used": None,
            "tool_result": {"pending_action": intent, "args": self._safe_args(args)},
        }

    def _execute_intent(self, conversation: Conversation, actor_user_id: int, intent: str, args: dict, state: dict) -> dict:
        tool_name = intent
        try:
            result = execute_tool(actor_user_id, intent, args)
            self._log_tool(conversation.id, tool_name, args, "success", result=result)
            state.pop("pending_action", None)
            state.pop("args", None)
            state["last_result"] = {"tool": tool_name, "ok": True}
            self._save_state(conversation, state)
            return {"reply": self._format_success(intent, result), "tool_used": tool_name, "tool_result": result}
        except ServiceError as exc:
            err = {"code": exc.code, "message": exc.message, "status_code": exc.status_code}
            self._log_tool(conversation.id, tool_name, args, "error", error=err)
            # Keep state for correction on validation/conflict errors
            state["last_error"] = err
            if exc.code in {"conflict", "invalid_time_range", "past_time", "appointment_not_found", "forbidden"}:
                # clear pending to avoid loops but keep args minimally
                state.pop("pending_action", None)
            self._save_state(conversation, state)
            return {
                "reply": f"I couldn't complete that: {exc.message}",
                "tool_used": tool_name,
                "tool_result": {"error": err},
            }
        except Exception as exc:  # pragma: no cover - defensive
            err = {"code": "internal_error", "message": "Unexpected error"}
            self._log_tool(conversation.id, tool_name, args, "error", error={"message": str(exc)})
            self._save_state(conversation, state)
            return {"reply": "I hit an internal error while handling that request.", "tool_used": tool_name, "tool_result": {"error": err}}

    def _map_llm_selection(self, selection: dict, actor_user_id: int) -> ParsedIntent | None:
        tool = selection.get("tool")
        raw = dict(selection.get("arguments") or {})
        args: dict[str, object] = {}
        if tool == "book_appointment":
            args = {
                "title": raw.get("title"),
                "date": raw.get("date"),
                "start_time": raw.get("start_time"),
                "end_time": raw.get("end_time"),
                "timezone": raw.get("timezone", "UTC"),
                "participant_ids": raw.get("participants") or raw.get("participant_ids") or [],
            }
        elif tool == "cancel_appointment":
            args = {"appointment_id": raw.get("appointment_id"), "reason": raw.get("reason")}
        elif tool == "reschedule_appointment":
            args = {
                "appointment_id": raw.get("appointment_id"),
                "date": raw.get("new_date"),
                "start_time": raw.get("new_start_time"),
                "end_time": raw.get("new_end_time"),
                "timezone": raw.get("timezone", "UTC"),
            }
        elif tool == "list_appointments":
            args = {"status": raw.get("status")}
        elif tool == "get_appointment":
            args = {"appointment_id": raw.get("appointment_id")}
        elif tool == "check_availability":
            args = {
                "participant_ids": raw.get("participants") or raw.get("participant_ids") or [actor_user_id],
                "date": raw.get("date"),
                "start_time": raw.get("start_time"),
                "end_time": raw.get("end_time"),
                "timezone": raw.get("timezone", "UTC"),
            }
        else:
            return None
        return ParsedIntent(intent=tool, args=args, missing=[], destructive=tool in {"book_appointment", "cancel_appointment", "reschedule_appointment"})

    def _load_history(self, conversation: Conversation) -> list[dict]:
        msgs = self.db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.asc(), Message.id.asc())
        ).all()
        return [{"role": m.role, "content": m.content} for m in msgs[-20:]]

    # ------------------------ Parsing / slot filling ------------------------
    def _parse_intent(self, text: str, actor_user_id: int) -> ParsedIntent:
        t = text.lower().strip()
        args = self._extract_common_args(text, actor_user_id)

        if any(w in t for w in ["hello", "hi", "hey"]):
            return ParsedIntent("greet", {}, [])
        if re.search(r"\b(cancel|delete)\b", t):
            return ParsedIntent("cancel_appointment", args, [], destructive=True)
        if re.search(r"\b(reschedule|move|shift)\b", t):
            return ParsedIntent("reschedule_appointment", args, [], destructive=True)
        if re.search(r"\b(add participant|add .* to (meeting|appointment)|invite)\b", t):
            return ParsedIntent("add_participant", args, [], destructive=False)
        if re.search(r"\b(remove participant|remove .* from (meeting|appointment))\b", t):
            return ParsedIntent("remove_participant", args, [], destructive=True)
        if re.search(r"\b(list|show|what are).*(appointment|meeting|schedule)\b", t) or t in {"list appointments", "show my appointments"}:
            # optional status
            if "cancel" in t:
                args["status"] = "cancelled"
            elif "upcoming" in t or "scheduled" in t:
                args["status"] = "scheduled"
            return ParsedIntent("list_appointments", args, [])
        if re.search(r"\b(check|available|availability|free)\b", t):
            return ParsedIntent("check_availability", args, [])
        if re.search(r"\b(get|show|details).*(appointment|meeting)\b", t):
            return ParsedIntent("get_appointment", args, [])
        if re.search(r"\b(book|schedule|create|set up|setup).*(appointment|meeting|call|review)?\b", t):
            # default title
            args.setdefault("title", self._infer_title(text) or "Meeting")
            args.setdefault("timezone", "UTC")
            return ParsedIntent("book_appointment", args, [], destructive=True)

        # If message contains a bare time/date maybe it's a follow-up; treat as unknown here.
        return ParsedIntent("unknown", args, [])

    def _extract_common_args(self, text: str, actor_user_id: int) -> dict[str, Any]:
        args: dict[str, Any] = {}
        appt_id = self._extract_appointment_id(text)
        if appt_id is not None:
            args["appointment_id"] = appt_id

        date = self._extract_date(text)
        if date:
            args["date"] = date
        times = self._extract_times(text)
        if len(times) >= 2:
            args["start_time"] = times[0]
            args["end_time"] = times[1]
        elif len(times) == 1:
            # If duration is present, compute end_time later when duration known; store start for now.
            args["start_time"] = times[0]

        duration = self._extract_duration_minutes(text)
        if duration:
            args["duration_minutes"] = duration
            if args.get("start_time") and not args.get("end_time"):
                st = datetime.strptime(args["start_time"], "%H:%M")
                et = st + timedelta(minutes=duration)
                args["end_time"] = et.strftime("%H:%M")

        tz = self._extract_timezone(text)
        if tz:
            args["timezone"] = tz

        participant_ids = self._extract_participant_ids_by_name(text, actor_user_id)
        if participant_ids:
            args["participant_ids"] = participant_ids
        # For add/remove participant single target
        single = self._extract_single_participant_id(text, actor_user_id)
        if single is not None:
            args["participant_id"] = single

        if "tomorrow" in text.lower() and "date" not in args:
            args["date"] = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
        if "today" in text.lower() and "date" not in args:
            args["date"] = datetime.now(UTC).date().isoformat()

        title = self._infer_title(text)
        if title:
            args["title"] = title
        return args

    def _extract_slot_updates(self, text: str, intent: str | None, actor_user_id: int) -> dict[str, Any]:
        # Used during pending actions; parse any args from freeform reply.
        args = self._extract_common_args(text, actor_user_id)
        # Handle simple "1 hour" reply
        if intent in {"book_appointment", "reschedule_appointment"} and "duration_minutes" not in args:
            m = re.search(r"\b(\d+)\s*(hour|hr|hours|minute|min|minutes)\b", text.lower())
            if m:
                args.update(self._duration_to_args(int(m.group(1)), m.group(2)))
        # Handle "YYYY-MM-DD HH:MM-HH:MM" compact replies
        if "date" not in args:
            d = self._extract_date(text)
            if d:
                args["date"] = d
        if "start_time" not in args or "end_time" not in args:
            times = self._extract_times(text)
            if len(times) == 2:
                args["start_time"], args["end_time"] = times
        return args

    def _duration_to_args(self, value: int, unit: str) -> dict[str, Any]:
        minutes = value * 60 if unit.startswith("hour") or unit == "hr" else value
        return {"duration_minutes": minutes}

    def _compute_missing(self, intent: str, args: dict[str, Any]) -> list[str]:
        required: list[str] = []
        if intent == "book_appointment":
            required = ["title", "date", "start_time", "end_time", "timezone"]
        elif intent == "cancel_appointment":
            required = ["appointment_id"]
        elif intent == "reschedule_appointment":
            required = ["appointment_id", "date", "start_time", "end_time", "timezone"]
        elif intent == "add_participant" or intent == "remove_participant":
            required = ["appointment_id", "participant_id"]
        elif intent == "get_appointment":
            required = ["appointment_id"]
        elif intent == "check_availability":
            required = ["date", "start_time", "end_time", "timezone"]
        elif intent == "list_appointments":
            required = []
        return [k for k in required if not args.get(k)]

    # ------------------------ Extraction helpers ------------------------
    def _extract_appointment_id(self, text: str) -> int | None:
        m = re.search(r"(?:appointment|meeting|id)\s*#?(\d+)", text.lower())
        if m:
            return int(m.group(1))
        m2 = re.search(r"\b#(\d+)\b", text)
        if m2:
            return int(m2.group(1))
        return None

    def _extract_date(self, text: str) -> str | None:
        m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        if m:
            return m.group(1)
        m = re.search(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b", text)
        if m:
            # assume DD/MM/YYYY for this project
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                return datetime(y, mo, d).date().isoformat()
            except ValueError:
                return None
        return None

    def _extract_times(self, text: str) -> list[str]:
        times: list[str] = []
        # 24h HH:MM
        for m in re.finditer(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text):
            times.append(f"{int(m.group(1)):02d}:{m.group(2)}")
        if times:
            # de-dup preserving order
            out = []
            for t in times:
                if t not in out:
                    out.append(t)
            return out[:2]

        # 12h like 3 PM / 3:30 pm
        for m in re.finditer(r"\b(\d{1,2})(?::([0-5]\d))?\s*(am|pm)\b", text.lower()):
            hh = int(m.group(1))
            mm = int(m.group(2) or "00")
            ap = m.group(3)
            if hh == 12:
                hh = 0
            if ap == "pm":
                hh += 12
            if 0 <= hh <= 23:
                times.append(f"{hh:02d}:{mm:02d}")
        out = []
        for t in times:
            if t not in out:
                out.append(t)
        return out[:2]

    def _extract_duration_minutes(self, text: str) -> int | None:
        t = text.lower()
        m = re.search(r"\b(\d+)\s*(hour|hours|hr|hrs)\b", t)
        if m:
            return int(m.group(1)) * 60
        m = re.search(r"\b(\d+)\s*(minute|minutes|min|mins)\b", t)
        if m:
            return int(m.group(1))
        if "half an hour" in t:
            return 30
        return None

    def _extract_timezone(self, text: str) -> str | None:
        # Common explicit IANA-like tokens
        m = re.search(r"\b([A-Za-z]+/[A-Za-z_]+)\b", text)
        if m:
            return m.group(1)
        if re.search(r"\bUTC\b", text, re.IGNORECASE):
            return "UTC"
        return None

    def _extract_participant_ids_by_name(self, text: str, actor_user_id: int) -> list[int]:
        # Simple name match: looks up users by first/last/name token presence.
        # Returns other users mentioned (excludes actor unless explicitly requested).
        users = self.db.scalars(select(User)).all()
        lowered = text.lower()
        found: list[int] = []
        for u in users:
            if u.id == actor_user_id:
                continue
            name = (u.name or "").lower().strip()
            email_local = (u.email or "").split("@")[0].lower()
            if name and re.search(rf"\b{re.escape(name)}\b", lowered) or email_local and re.search(rf"\b{re.escape(email_local)}\b", lowered):
                found.append(u.id)
        # Also support "with <Name>" pattern for single-word names not exact matched
        m = re.search(r"\bwith\s+([A-Za-z][A-Za-z0-9_-]{1,40})\b", text)
        if m:
            token = m.group(1).lower()
            for u in users:
                if u.id == actor_user_id:
                    continue
                if (token in (u.name or "").lower() or token == (u.email or "").split("@")[0].lower()) and u.id not in found:
                    found.append(u.id)
        return found

    def _extract_single_participant_id(self, text: str, actor_user_id: int) -> int | None:
        ids = self._extract_participant_ids_by_name(text, actor_user_id)
        if len(ids) == 1:
            return ids[0]
        m = re.search(r"\buser\s*(\d+)\b", text.lower())
        if m:
            return int(m.group(1))
        return None

    def _infer_title(self, text: str) -> str | None:
        # Try to capture "schedule/book <title> ..."
        m = re.search(r"\b(?:schedule|book|create|set up|setup)\s+(?:a\s+)?(.+?)(?:\s+with\s+|\s+tomorrow\b|\s+today\b|\s+on\b|\s+at\b|$)", text, re.IGNORECASE)
        if m:
            title = m.group(1).strip().strip('"\'')
            # avoid generic words
            if title.lower() in {"meeting", "appointment", "call", "a meeting", "an appointment"}:
                return "Meeting" if "meeting" in title.lower() else "Appointment"
            # trim overly long
            if 1 <= len(title) <= 80:
                return title[0].upper() + title[1:]
        return None

    # ------------------------ State / logging / formatting ------------------------
    def _load_state(self, conversation: Conversation) -> dict:
        if not conversation.state_json:
            return {}
        try:
            return json.loads(conversation.state_json)
        except Exception:
            return {}

    def _save_state(self, conversation: Conversation, state: dict) -> None:
        conversation.state_json = json.dumps(state, default=str)
        self.db.add(conversation)
        self.db.commit()
        self.db.refresh(conversation)

    def _log_tool(self, conversation_id: int | None, tool_name: str, args: dict, status: str, result: dict | None = None, error: dict | None = None) -> None:
        def scrub(obj):
            if isinstance(obj, dict):
                out = {}
                for k, v in obj.items():
                    if any(s in k.lower() for s in ["password", "secret", "token", "api_key"]):
                        out[k] = "[REDACTED]"
                    else:
                        out[k] = scrub(v)
                return out
            if isinstance(obj, list):
                return [scrub(x) for x in obj]
            return obj

        self.db.add(
            AgentLog(
                conversation_id=conversation_id,
                tool_name=tool_name,
                input_summary=json.dumps(scrub(args), default=str)[:4000],
                execution_status=status,
                result_summary=json.dumps(scrub(result), default=str)[:4000] if result is not None else None,
                error_details=json.dumps(scrub(error), default=str)[:4000] if error is not None else None,
            )
        )
        self.db.commit()

    def _missing_prompt(self, intent: str, missing: list[str], args: dict) -> str:
        labels = {
            "title": "a meeting title",
            "date": "the date (YYYY-MM-DD)",
            "start_time": "the start time (HH:MM)",
            "end_time": "the end time (HH:MM) or duration",
            "timezone": "the timezone (e.g. UTC or Asia/Kolkata)",
            "appointment_id": "the appointment ID",
            "participant_id": "the participant (name or user ID)",
        }
        asked = [labels.get(m, m) for m in missing]
        if len(asked) == 1:
            return f"I can do that. Please provide {asked[0]}."
        return "I need a bit more information: " + ", ".join(asked) + "."

    def _confirmation_prompt(self, intent: str, args: dict) -> str:
        if intent == "book_appointment":
            return (
                f"Confirm booking '{args.get('title')}' on {args.get('date')} {args.get('start_time')}-{args.get('end_time')} "
                f"({args.get('timezone', 'UTC')})"
                + (f" with participants {args.get('participant_ids')}" if args.get("participant_ids") else "")
                + "? Reply 'yes' to confirm or 'no' to cancel."
            )
        if intent == "cancel_appointment":
            return f"Confirm cancelling appointment #{args.get('appointment_id')}? Reply 'yes' to confirm or 'no' to stop."
        if intent == "reschedule_appointment":
            return (
                f"Confirm rescheduling appointment #{args.get('appointment_id')} to {args.get('date')} "
                f"{args.get('start_time')}-{args.get('end_time')} ({args.get('timezone', 'UTC')})? Reply 'yes' or 'no'."
            )
        if intent == "remove_participant":
            return f"Confirm removing user {args.get('participant_id')} from appointment #{args.get('appointment_id')}? Reply 'yes' or 'no'."
        return "Please confirm this action (yes/no)."

    def _format_success(self, intent: str, result: dict) -> str:
        if intent == "book_appointment":
            return f"Appointment booked (ID: {result['id']}) for {result['start_datetime']} to {result['end_datetime']}."
        if intent == "cancel_appointment":
            return f"Appointment #{result['appointment_id']} is {result['status']}."
        if intent == "reschedule_appointment":
            return f"Appointment #{result['id']} rescheduled to {result['start_datetime']} - {result['end_datetime']}."
        if intent == "add_participant":
            return f"Participant added to appointment #{result['id']}."
        if intent == "remove_participant":
            return f"Participant removed from appointment #{result['id']}."
        if intent == "get_appointment":
            return f"Appointment #{result['id']}: {result['title']} ({result['status']}) {result['start_datetime']} - {result['end_datetime']}."
        if intent == "list_appointments":
            items = result.get("items", [])
            if not items:
                return "No appointments found."
            lines = [f"Found {len(items)} appointment(s):"]
            for a in items[:10]:
                lines.append(f"- #{a['id']} {a['title']} [{a['status']}] {a['start_datetime']}")
            return "\n".join(lines)
        if intent == "check_availability":
            return "Time slot is available." if result.get("available") else f"Time slot has conflicts ({len(result.get('conflicts', []))})."
        return "Done."

    def _safe_args(self, args: dict) -> dict:
        out = {}
        for k, v in args.items():
            if any(s in k.lower() for s in ["password", "secret", "token", "api_key"]):
                continue
            out[k] = v
        return out

