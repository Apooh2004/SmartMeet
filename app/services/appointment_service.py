from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import (
    Appointment,
    AppointmentStatus,
    AuditLog,
    IdempotencyKey,
    Participant,
    User,
)


class ServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400, code: str = "bad_request"):
        self.message = message
        self.status_code = status_code
        self.code = code
        super().__init__(message)


@dataclass
class TimeWindow:
    start: datetime
    end: datetime
    timezone: str


def parse_timezone(tz_name: str) -> ZoneInfo | timezone:
    if tz_name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ServiceError(f"Invalid timezone: {tz_name}", 422, "invalid_timezone") from exc


def parse_window(date_str: str, start_time: str, end_time: str, tz_name: str) -> TimeWindow:
    tz = parse_timezone(tz_name)
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
        st = datetime.strptime(start_time, "%H:%M").time()
        et = datetime.strptime(end_time, "%H:%M").time()
    except ValueError as exc:
        raise ServiceError("Invalid date/time format. Use date=YYYY-MM-DD and time=HH:MM", 422, "invalid_datetime") from exc

    start_local = datetime.combine(d, st, tzinfo=tz)
    end_local = datetime.combine(d, et, tzinfo=tz)
    # If end is before/equal start, treat as invalid for this phase (no overnight support in create payload)
    if end_local <= start_local:
        raise ServiceError("start_time must be before end_time", 422, "invalid_time_range")

    start_utc = start_local.astimezone(UTC)
    end_utc = end_local.astimezone(UTC)
    duration_minutes = (end_utc - start_utc).total_seconds() / 60
    if duration_minutes > settings.max_duration_minutes:
        raise ServiceError(
            f"Appointment duration exceeds the {settings.max_duration_minutes}-minute limit",
            422,
            "duration_exceeded",
        )
    return TimeWindow(start=start_utc, end=end_utc, timezone=tz_name)


def ensure_not_past(window: TimeWindow) -> None:
    # allow a small skew
    if window.start < datetime.now(UTC) - timedelta(minutes=1):
        raise ServiceError("Appointment start time cannot be in the past", 422, "past_time")


def get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise ServiceError(f"User {user_id} not found", 404, "user_not_found")
    return user


def get_appointment_or_404(db: Session, appointment_id: int) -> Appointment:
    appt = db.get(Appointment, appointment_id)
    if not appt:
        raise ServiceError(f"Appointment {appointment_id} not found", 404, "appointment_not_found")
    return appt


def user_can_access_appointment(db: Session, appointment: Appointment, user_id: int) -> bool:
    if appointment.organizer_id == user_id:
        return True
    stmt = select(Participant.id).where(
        Participant.appointment_id == appointment.id, Participant.user_id == user_id
    )
    return db.scalar(stmt) is not None


def assert_can_view(db: Session, appointment: Appointment, user_id: int) -> None:
    if not user_can_access_appointment(db, appointment, user_id):
        raise ServiceError("Not authorized to access this appointment", 403, "forbidden")


def assert_can_modify(appointment: Appointment, user_id: int) -> None:
    if appointment.organizer_id != user_id:
        raise ServiceError("Only the organizer can modify this appointment", 403, "forbidden")


def normalize_idempotency_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    cleaned = idempotency_key.strip()
    if not cleaned:
        return None
    if len(cleaned) > 120:
        raise ServiceError("Idempotency-Key is too long", 422, "invalid_idempotency_key")
    return cleaned


def cached_idempotency_response(db: Session, actor_user_id: int, idempotency_key: str | None) -> dict | None:
    if not idempotency_key:
        return None
    row = db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.actor_id == actor_user_id,
            IdempotencyKey.key == idempotency_key,
        )
    )
    if not row:
        return None
    return json.loads(row.response_json)


def acquire_conflict_lock(db: Session, participant_ids: list[int], start: datetime) -> None:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return
    material = f"{sorted(set(participant_ids))}:{start.isoformat()}".encode()
    lock_key = int.from_bytes(hashlib.sha256(material).digest()[:8], "big") % (2**63 - 1)
    db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock_key})


def store_idempotency_response(db: Session, actor_user_id: int, idempotency_key: str | None, response: dict) -> None:
    if idempotency_key:
        db.add(
            IdempotencyKey(
                actor_id=actor_user_id,
                key=idempotency_key,
                response_json=json.dumps(response, default=str),
            )
        )


def find_conflicts(
    db: Session,
    participant_ids: list[int],
    start: datetime,
    end: datetime,
    exclude_appointment_id: int | None = None,
) -> list[dict]:
    if not participant_ids:
        return []
    stmt = (
        select(Appointment.id, Appointment.title, Appointment.start_datetime, Appointment.end_datetime, Participant.user_id)
        .join(Participant, Participant.appointment_id == Appointment.id)
        .where(
            Participant.user_id.in_(participant_ids),
            Appointment.status == AppointmentStatus.SCHEDULED.value,
            Appointment.start_datetime < end,
            Appointment.end_datetime > start,
        )
    )
    if exclude_appointment_id is not None:
        stmt = stmt.where(Appointment.id != exclude_appointment_id)
    rows = db.execute(stmt).all()
    conflicts = []
    for appt_id, title, s, e, uid in rows:
        conflicts.append(
            {
                "appointment_id": appt_id,
                "title": title,
                "user_id": uid,
                "start_datetime": s.isoformat(),
                "end_datetime": e.isoformat(),
            }
        )
    return conflicts


def serialize_appointment(db: Session, appointment: Appointment) -> dict:
    # Ensure participants loaded
    participant_rows = (
        db.execute(
            select(Participant.user_id, Participant.role, User.name, User.email)
            .join(User, User.id == Participant.user_id)
            .where(Participant.appointment_id == appointment.id)
            .order_by(Participant.user_id)
        ).all()
    )
    participants = [
        {"user_id": uid, "role": role, "name": name, "email": email}
        for uid, role, name, email in participant_rows
    ]
    return {
        "id": appointment.id,
        "title": appointment.title,
        "description": appointment.description,
        "organizer_id": appointment.organizer_id,
        "start_datetime": appointment.start_datetime,
        "end_datetime": appointment.end_datetime,
        "timezone": appointment.timezone,
        "status": appointment.status,
        "participants": participants,
        "created_at": appointment.created_at,
        "updated_at": appointment.updated_at,
    }


def audit(
    db: Session,
    *,
    actor_id: int | None,
    action: str,
    resource_type: str,
    resource_id: str | None,
    previous_state: dict | None = None,
    new_state: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            previous_state=json.dumps(previous_state, default=str) if previous_state is not None else None,
            new_state=json.dumps(new_state, default=str) if new_state is not None else None,
        )
    )


def check_availability(
    db: Session,
    *,
    actor_user_id: int,
    participant_ids: list[int],
    date: str,
    start_time: str,
    end_time: str,
    timezone_name: str = "UTC",
    exclude_appointment_id: int | None = None,
) -> dict:
    window = parse_window(date, start_time, end_time, timezone_name)
    if window.start < window.end and window.end <= window.start:
        pass  # unreachable; parse_window validates
    unique_ids = list(dict.fromkeys(participant_ids))
    for uid in unique_ids:
        get_user_or_404(db, uid)
    conflicts = find_conflicts(db, unique_ids, window.start, window.end, exclude_appointment_id)
    # Only expose conflicts for appointments the actor can view
    visible_conflicts = []
    for c in conflicts:
        appt = db.get(Appointment, c["appointment_id"])
        if appt and user_can_access_appointment(db, appt, actor_user_id):
            visible_conflicts.append(c)
        else:
            visible_conflicts.append(
                {
                    "appointment_id": c["appointment_id"],
                    "user_id": c["user_id"],
                    "start_datetime": c["start_datetime"],
                    "end_datetime": c["end_datetime"],
                    "title": "Busy (details hidden)",
                }
            )
    return {"available": len(conflicts) == 0, "conflicts": visible_conflicts, "window": {
        "start_datetime": window.start.isoformat(),
        "end_datetime": window.end.isoformat(),
        "timezone": timezone_name,
    }}


def create_appointment(
    db: Session,
    *,
    actor_user_id: int,
    title: str,
    description: str | None,
    date: str,
    start_time: str,
    end_time: str,
    timezone_name: str,
    participant_ids: list[int],
    idempotency_key: str | None = None,
) -> dict:
    key = normalize_idempotency_key(idempotency_key)
    cached = cached_idempotency_response(db, actor_user_id, key)
    if cached is not None:
        return cached

    organizer = get_user_or_404(db, actor_user_id)
    window = parse_window(date, start_time, end_time, timezone_name)
    ensure_not_past(window)

    all_participants = list(dict.fromkeys([organizer.id] + participant_ids))
    for uid in all_participants:
        get_user_or_404(db, uid)

    acquire_conflict_lock(db, all_participants, window.start)
    conflicts = find_conflicts(db, all_participants, window.start, window.end)
    if conflicts:
        raise ServiceError("Scheduling conflict detected", 409, "conflict")

    appt = Appointment(
        title=title.strip(),
        description=description.strip() if description else None,
        organizer_id=organizer.id,
        start_datetime=window.start,
        end_datetime=window.end,
        timezone=timezone_name,
        status=AppointmentStatus.SCHEDULED.value,
    )
    db.add(appt)
    db.flush()

    for uid in all_participants:
        db.add(
            Participant(
                appointment_id=appt.id,
                user_id=uid,
                role="organizer" if uid == organizer.id else "attendee",
            )
        )
    db.flush()

    response = serialize_appointment(db, appt)
    store_idempotency_response(db, actor_user_id, key, response)
    audit(
        db,
        actor_id=actor_user_id,
        action="appointment.create",
        resource_type="appointment",
        resource_id=str(appt.id),
        new_state={"title": appt.title, "start": appt.start_datetime.isoformat(), "end": appt.end_datetime.isoformat()},
    )
    db.commit()
    db.refresh(appt)
    return response


def list_appointments(
    db: Session,
    *,
    actor_user_id: int,
    status: str | None = None,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
) -> list[dict]:
    stmt = (
        select(Appointment)
        .join(Participant, Participant.appointment_id == Appointment.id)
        .where(Participant.user_id == actor_user_id)
    )
    if status:
        stmt = stmt.where(Appointment.status == status)
    if from_dt:
        stmt = stmt.where(Appointment.end_datetime >= from_dt)
    if to_dt:
        stmt = stmt.where(Appointment.start_datetime <= to_dt)
    stmt = stmt.distinct().order_by(Appointment.start_datetime.asc())
    appts = db.scalars(stmt).all()
    return [serialize_appointment(db, a) for a in appts]


def get_appointment(db: Session, *, actor_user_id: int, appointment_id: int) -> dict:
    appt = get_appointment_or_404(db, appointment_id)
    assert_can_view(db, appt, actor_user_id)
    return serialize_appointment(db, appt)


def cancel_appointment(
    db: Session, *, actor_user_id: int, appointment_id: int, reason: str | None = None
) -> dict:
    appt = get_appointment_or_404(db, appointment_id)
    assert_can_modify(appt, actor_user_id)

    if appt.status == AppointmentStatus.CANCELLED.value:
        return {"appointment_id": appt.id, "status": appt.status, "message": "Appointment already cancelled"}
    if appt.status == AppointmentStatus.COMPLETED.value:
        raise ServiceError("Completed appointments cannot be cancelled", 409, "invalid_state")

    prev = {"status": appt.status}
    appt.status = AppointmentStatus.CANCELLED.value
    appt.updated_at = datetime.now(UTC)
    audit(
        db,
        actor_id=actor_user_id,
        action="appointment.cancel",
        resource_type="appointment",
        resource_id=str(appt.id),
        previous_state=prev,
        new_state={"status": appt.status, "reason": reason},
    )
    db.commit()
    db.refresh(appt)
    return {"appointment_id": appt.id, "status": appt.status, "message": "Appointment cancelled"}


def reschedule_appointment(
    db: Session,
    *,
    actor_user_id: int,
    appointment_id: int,
    date: str,
    start_time: str,
    end_time: str,
    timezone_name: str,
) -> dict:
    appt = get_appointment_or_404(db, appointment_id)
    assert_can_modify(appt, actor_user_id)
    if appt.status != AppointmentStatus.SCHEDULED.value:
        raise ServiceError("Only scheduled appointments can be rescheduled", 409, "invalid_state")

    window = parse_window(date, start_time, end_time, timezone_name)
    ensure_not_past(window)

    participant_ids = [row[0] for row in db.execute(select(Participant.user_id).where(Participant.appointment_id == appt.id)).all()]
    acquire_conflict_lock(db, participant_ids, window.start)
    conflicts = find_conflicts(db, participant_ids, window.start, window.end, exclude_appointment_id=appt.id)
    if conflicts:
        raise ServiceError("Scheduling conflict detected", 409, "conflict")

    prev = {
        "start_datetime": appt.start_datetime.isoformat(),
        "end_datetime": appt.end_datetime.isoformat(),
        "timezone": appt.timezone,
    }
    appt.start_datetime = window.start
    appt.end_datetime = window.end
    appt.timezone = timezone_name
    appt.updated_at = datetime.now(UTC)
    audit(
        db,
        actor_id=actor_user_id,
        action="appointment.reschedule",
        resource_type="appointment",
        resource_id=str(appt.id),
        previous_state=prev,
        new_state={
            "start_datetime": appt.start_datetime.isoformat(),
            "end_datetime": appt.end_datetime.isoformat(),
            "timezone": appt.timezone,
        },
    )
    db.commit()
    db.refresh(appt)
    return serialize_appointment(db, appt)


def add_participant(db: Session, *, actor_user_id: int, appointment_id: int, participant_id: int, role: str = "attendee") -> dict:
    appt = get_appointment_or_404(db, appointment_id)
    assert_can_modify(appt, actor_user_id)
    if appt.status != AppointmentStatus.SCHEDULED.value:
        raise ServiceError("Cannot modify participants for a non-scheduled appointment", 409, "invalid_state")
    get_user_or_404(db, participant_id)

    existing = db.scalar(
        select(Participant).where(Participant.appointment_id == appointment_id, Participant.user_id == participant_id)
    )
    if existing:
        raise ServiceError("Participant already exists in appointment", 409, "duplicate_participant")

    # Conflict check for the new participant
    acquire_conflict_lock(db, [participant_id], appt.start_datetime)
    conflicts = find_conflicts(db, [participant_id], appt.start_datetime, appt.end_datetime, exclude_appointment_id=appt.id)
    if conflicts:
        raise ServiceError("Participant has a scheduling conflict", 409, "conflict")

    db.add(Participant(appointment_id=appointment_id, user_id=participant_id, role=role or "attendee"))
    audit(
        db,
        actor_id=actor_user_id,
        action="appointment.participant_add",
        resource_type="appointment",
        resource_id=str(appointment_id),
        new_state={"participant_id": participant_id, "role": role},
    )
    db.commit()
    db.refresh(appt)
    return serialize_appointment(db, appt)


def remove_participant(db: Session, *, actor_user_id: int, appointment_id: int, participant_id: int) -> dict:
    appt = get_appointment_or_404(db, appointment_id)
    assert_can_modify(appt, actor_user_id)
    if appt.status != AppointmentStatus.SCHEDULED.value:
        raise ServiceError("Cannot modify participants for a non-scheduled appointment", 409, "invalid_state")
    if participant_id == appt.organizer_id:
        raise ServiceError("Organizer cannot be removed from the appointment", 409, "cannot_remove_organizer")

    participant = db.scalar(
        select(Participant).where(Participant.appointment_id == appointment_id, Participant.user_id == participant_id)
    )
    if not participant:
        raise ServiceError("Participant not found in appointment", 404, "participant_not_found")

    db.delete(participant)
    audit(
        db,
        actor_id=actor_user_id,
        action="appointment.participant_remove",
        resource_type="appointment",
        resource_id=str(appointment_id),
        previous_state={"participant_id": participant_id},
    )
    db.commit()
    db.refresh(appt)
    return serialize_appointment(db, appt)
