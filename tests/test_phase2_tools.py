from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.database.connection import SessionLocal
from app.models.entities import User
from app.services import appointment_service


def test_invalid_time_range_rejected():
    db: Session = SessionLocal()
    try:
        for u in db.query(User).all():
            db.delete(u)
        db.commit()
        user = User(name="A", email="a@example.com")
        db.add(user)
        db.commit()
        db.refresh(user)
        day = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
        try:
            appointment_service.create_appointment(
                db,
                actor_user_id=user.id,
                title="Bad",
                description=None,
                date=day,
                start_time="15:00",
                end_time="14:00",
                timezone_name="UTC",
                participant_ids=[],
            )
        except appointment_service.ServiceError as exc:
            assert exc.code == "invalid_time_range"
        else:
            raise AssertionError("expected invalid_time_range")
    finally:
        db.close()


def test_tool_executor_unknown_tool():
    from app.agent.tool_executor import execute_tool

    try:
        execute_tool(1, "drop_database", {})
    except appointment_service.ServiceError as exc:
        assert exc.code == "unsupported_tool"
    else:
        raise AssertionError("expected unsupported_tool")
