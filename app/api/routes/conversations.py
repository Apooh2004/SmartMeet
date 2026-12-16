from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.runtime import AgentRuntime
from app.core.security import get_current_user_id
from app.database.connection import get_db
from app.models.entities import Conversation, Message, MessageRole, utcnow
from app.schemas.schemas import (
    AgentReplyOut,
    ConversationDetailOut,
    ConversationOut,
    MessageIn,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _get_owned_conversation(db: Session, conversation_id: int, user_id: int) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.user_id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized to access this conversation")
    return conv


@router.post("", response_model=ConversationOut, status_code=201)
def create_conversation(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)):
    conv = Conversation(user_id=user_id)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


@router.get("/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(conversation_id: int, db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)):
    conv = _get_owned_conversation(db, conversation_id, user_id)
    msgs = db.scalars(select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at.asc(), Message.id.asc())).all()
    return {"conversation": conv, "messages": msgs}


@router.post("/{conversation_id}/messages", response_model=AgentReplyOut)
def post_message(
    conversation_id: int,
    payload: MessageIn,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
):
    conv = _get_owned_conversation(db, conversation_id, user_id)
    user_msg = Message(conversation_id=conv.id, role=MessageRole.USER.value, content=payload.content.strip())
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    runtime = AgentRuntime(db)
    result = runtime.handle_message(conversation=conv, actor_user_id=user_id, user_message=payload.content.strip())

    assistant_msg = Message(conversation_id=conv.id, role=MessageRole.ASSISTANT.value, content=result["reply"])
    db.add(assistant_msg)
    conv.updated_at = utcnow()
    db.commit()

    return {
        "conversation_id": conv.id,
        "reply": result["reply"],
        "tool_used": result.get("tool_used"),
        "tool_result": result.get("tool_result"),
    }
