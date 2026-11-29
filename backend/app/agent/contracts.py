"""Typed contracts shared by routing, workflows, tools, and observability."""
from __future__ import annotations

from dataclasses import dataclass, field
from contextvars import ContextVar
from enum import StrEnum
from typing import Any


class AgentStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    CLARIFICATION = "clarification"
    NO_SOLUTION = "no_solution"
    TOOL_ERROR = "tool_error"
    MODEL_ERROR = "model_error"
    AUTHORIZATION_ERROR = "authorization_error"


@dataclass(frozen=True)
class AgentRequest:
    request_id: str
    user_id: int
    query: str
    mode: str = "chat"


@dataclass
class AgentResult:
    status: AgentStatus
    message: str = ""
    data: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    side_effects: list[dict[str, Any]] = field(default_factory=list)
    retryable: bool = False
    code: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in (AgentStatus.SUCCESS, AgentStatus.PARTIAL)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "message": self.message,
            "data": self.data,
            "citations": self.citations,
            "side_effects": self.side_effects,
            "retryable": self.retryable,
            "code": self.code,
        }


# LangGraph executes tools in child tasks. The shared request-local dictionary
# preserves typed outcomes across those tasks while tools return legacy text.
stream_results: ContextVar[dict[str, AgentResult] | None] = ContextVar("stream_results", default=None)


def legacy_message(result: AgentResult) -> str:
    results = stream_results.get()
    if results is not None:
        results[result.message] = result
    return result.message
