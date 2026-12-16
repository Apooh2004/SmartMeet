from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user_id
from app.database.connection import get_db
from app.models.entities import AgentLog, AuditLog, Conversation
from app.schemas.schemas import AgentLogOut, AuditLogOut, LogsOut

router = APIRouter(prefix="/logs", tags=["logs"])


@router.get("", response_model=LogsOut)
def get_my_logs(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    audit_logs = db.scalars(
        select(AuditLog).where(AuditLog.actor_id == user_id).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
    ).all()
    agent_logs = db.scalars(
        select(AgentLog)
        .join(Conversation, Conversation.id == AgentLog.conversation_id)
        .where(Conversation.user_id == user_id)
        .order_by(AgentLog.created_at.desc(), AgentLog.id.desc())
        .limit(limit)
    ).all()
    return {
        "audit": [AuditLogOut.model_validate(log) for log in audit_logs],
        "agent": [AgentLogOut.model_validate(log) for log in agent_logs],
    }
