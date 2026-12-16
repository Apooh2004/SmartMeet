from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.security import get_current_user_id
from app.database.connection import get_db
from app.schemas.schemas import (
    AppointmentCreate,
    AppointmentListOut,
    AppointmentOut,
    AppointmentUpdate,
    AvailabilityCheck,
    AvailabilityResult,
    ParticipantAdd,
)
from app.services import appointment_service
from app.services.appointment_service import ServiceError

router = APIRouter(prefix="/appointments", tags=["appointments"])


def _handle_service_error(exc: ServiceError):
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})


@router.post("", response_model=AppointmentOut, status_code=201)
def create_appointment(
    payload: AppointmentCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        return appointment_service.create_appointment(
            db,
            actor_user_id=user_id,
            title=payload.title,
            description=payload.description,
            date=payload.date,
            start_time=payload.start_time,
            end_time=payload.end_time,
            timezone_name=payload.timezone,
            participant_ids=payload.participant_ids,
            idempotency_key=idempotency_key,
        )
    except ServiceError as exc:
        _handle_service_error(exc)


@router.get("", response_model=AppointmentListOut)
def list_appointments(
    status: str | None = Query(default=None),
    from_dt: datetime | None = Query(default=None),
    to_dt: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        items = appointment_service.list_appointments(
            db, actor_user_id=user_id, status=status, from_dt=from_dt, to_dt=to_dt
        )
        return {"items": items, "total": len(items)}
    except ServiceError as exc:
        _handle_service_error(exc)


@router.get("/{appointment_id}", response_model=AppointmentOut)
def get_appointment(
    appointment_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        return appointment_service.get_appointment(db, actor_user_id=user_id, appointment_id=appointment_id)
    except ServiceError as exc:
        _handle_service_error(exc)


@router.patch("/{appointment_id}", response_model=AppointmentOut)
def update_appointment(
    appointment_id: int,
    payload: AppointmentUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        # Phase 1 supports reschedule fields and title/description update through direct DB update.
        appt = appointment_service.get_appointment_or_404(db, appointment_id)
        appointment_service.assert_can_modify(appt, user_id)
        changed = False
        if payload.title is not None:
            appt.title = payload.title.strip()
            changed = True
        if payload.description is not None:
            appt.description = payload.description.strip() if payload.description else None
            changed = True
        if payload.status is not None and payload.status.value != appt.status:
            raise HTTPException(status_code=400, detail="Use dedicated endpoint for status transitions")
        # If any time fields provided, require full set
        time_fields = [payload.date, payload.start_time, payload.end_time]
        if any(time_fields):
            if not all(time_fields):
                raise HTTPException(status_code=422, detail="date, start_time, and end_time are required together")
            return appointment_service.reschedule_appointment(
                db,
                actor_user_id=user_id,
                appointment_id=appointment_id,
                date=payload.date,  # type: ignore[arg-type]
                start_time=payload.start_time,  # type: ignore[arg-type]
                end_time=payload.end_time,  # type: ignore[arg-type]
                timezone_name=payload.timezone or appt.timezone,
            )
        if changed:
            appointment_service.audit(
                db,
                actor_id=user_id,
                action="appointment.update",
                resource_type="appointment",
                resource_id=str(appointment_id),
                new_state={"title": appt.title, "description": appt.description},
            )
            db.commit()
            db.refresh(appt)
        return appointment_service.serialize_appointment(db, appt)
    except ServiceError as exc:
        _handle_service_error(exc)


@router.delete("/{appointment_id}")
def cancel_appointment(
    appointment_id: int,
    reason: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        return appointment_service.cancel_appointment(db, actor_user_id=user_id, appointment_id=appointment_id, reason=reason)
    except ServiceError as exc:
        _handle_service_error(exc)


@router.post("/{appointment_id}/participants", response_model=AppointmentOut)
def add_participant(
    appointment_id: int,
    payload: ParticipantAdd,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        return appointment_service.add_participant(
            db,
            actor_user_id=user_id,
            appointment_id=appointment_id,
            participant_id=payload.participant_id,
            role=payload.role,
        )
    except ServiceError as exc:
        _handle_service_error(exc)


@router.delete("/{appointment_id}/participants/{participant_id}", response_model=AppointmentOut)
def remove_participant(
    appointment_id: int,
    participant_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        return appointment_service.remove_participant(
            db,
            actor_user_id=user_id,
            appointment_id=appointment_id,
            participant_id=participant_id,
        )
    except ServiceError as exc:
        _handle_service_error(exc)


@router.post("/availability/check", response_model=AvailabilityResult)
def check_availability(
    payload: AvailabilityCheck,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    try:
        result = appointment_service.check_availability(
            db,
            actor_user_id=user_id,
            participant_ids=payload.participant_ids,
            date=payload.date,
            start_time=payload.start_time,
            end_time=payload.end_time,
            timezone_name=payload.timezone,
        )
        return {"available": result["available"], "conflicts": result["conflicts"]}
    except ServiceError as exc:
        _handle_service_error(exc)
