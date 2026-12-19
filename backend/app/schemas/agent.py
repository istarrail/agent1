from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

CHAT_QUERY_MAX_LENGTH = 1000


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=CHAT_QUERY_MAX_LENGTH)
    mode: Literal["chat", "travel_plan"] = "chat"
    request_id: UUID | None = None
    remember_plan: bool = False
    thread_id: UUID | None = None
    revision: int | None = Field(default=None, ge=1, strict=True)
    billing_ref: UUID | None = None

    @field_validator("query")
    @classmethod
    def require_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("消息不能为空")
        return value
