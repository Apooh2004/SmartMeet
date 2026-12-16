from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.entities import AppointmentStatus


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)


class UserLogin(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ParticipantOut(BaseModel):
    user_id: int
    role: str
    name: str | None = None
    email: str | None = None


class AppointmentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    date: str = Field(description="YYYY-MM-DD")
    start_time: str = Field(description="HH:MM 24h")
    end_time: str = Field(description="HH:MM 24h")
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    participant_ids: list[int] = Field(default_factory=list)

    @field_validator("participant_ids")
    @classmethod
    def unique_participants(cls, v: list[int]) -> list[int]:
        seen = set()
        out = []
        for pid in v:
            if pid not in seen:
                seen.add(pid)
                out.append(pid)
        return out


class AppointmentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    status: AppointmentStatus | None = None


class AppointmentOut(BaseModel):
    id: int
    title: str
    description: str | None
    organizer_id: int
    start_datetime: datetime
    end_datetime: datetime
    timezone: str
    status: str
    participants: list[ParticipantOut] = []
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class AppointmentListOut(BaseModel):
    items: list[AppointmentOut]
    total: int


class AvailabilityCheck(BaseModel):
    participant_ids: list[int] = Field(default_factory=list)
    date: str
    start_time: str
    end_time: str
    timezone: str = "UTC"


class AvailabilityResult(BaseModel):
    available: bool
    conflicts: list[dict] = []


class ParticipantAdd(BaseModel):
    participant_id: int
    role: str = Field(default="attendee", max_length=32)


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class ConversationOut(BaseModel):
    id: int
    user_id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class MessageOut(BaseModel):
    id: int
    conversation_id: int
    role: str
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationDetailOut(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]


class AgentReplyOut(BaseModel):
    conversation_id: int
    reply: str
    tool_used: str | None = None
    tool_result: dict | None = None


class AuditLogOut(BaseModel):
    id: int
    actor_id: int | None
    action: str
    resource_type: str
    resource_id: str | None
    previous_state: str | None
    new_state: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class AgentLogOut(BaseModel):
    id: int
    conversation_id: int | None
    tool_name: str | None
    execution_status: str
    input_summary: str | None
    result_summary: str | None
    error_details: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class LogsOut(BaseModel):
    audit: list[AuditLogOut]
    agent: list[AgentLogOut]
