"""Decode persisted outcomes without exposing private memory or retrying a committed write."""

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import AgentResult, AgentStatus


class _Receipt(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    status: str
    message: str
    data: dict | None = None
    citations: list[dict] = Field(default_factory=list)
    side_effects: list[dict] = Field(default_factory=list)
    retryable: bool = False
    code: str | None = None


def restore_result(raw: object) -> AgentResult:
    try:
        payload = _Receipt.model_validate(raw)
        status = AgentStatus(payload.status)
    except ValueError:
        return AgentResult(
            AgentStatus.TOOL_ERROR,
            "已找到提交记录，但无法读取结果。请先核对记录。",
            code="receipt_unreadable",
            retryable=False,
        )
    return AgentResult(status=status, **payload.model_dump(exclude={"status"}))
