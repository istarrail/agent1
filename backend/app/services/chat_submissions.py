"""Coalesce identical in-flight requests on one event loop. Durable replay stays in MySQL."""

import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
from typing import NamedTuple
from uuid import UUID

from fastapi import HTTPException

from app.agent.contracts import AgentResult, AgentStatus
from app.schemas.agent import ChatRequest


class Submission(NamedTuple):
    owner: bool
    outcome: asyncio.Future[AgentResult]


_inflight: dict[tuple[asyncio.AbstractEventLoop, int, UUID], tuple[bytes, asyncio.Future[AgentResult]]] = {}


@asynccontextmanager
async def share_submission(request: ChatRequest, user_id: int):
    """Keep the owner alive through the streaming response, including early exits."""
    if not request.request_id:
        yield None
        return
    loop = asyncio.get_running_loop()
    key = (loop, user_id, request.request_id)
    digest = sha256(request.model_dump_json(exclude={"request_id"}).encode()).digest()
    if key in _inflight:
        previous, future = _inflight[key]
        if digest != previous:
            raise HTTPException(409, "此提交编号正在处理另一条消息")
        yield Submission(False, future)
        return

    # No await between lookup and registration on this event loop.
    future = loop.create_future()
    _inflight[key] = (digest, future)
    try:
        yield Submission(True, future)
    finally:
        del _inflight[key]
        if not future.done():
            future.set_result(
                AgentResult(
                    AgentStatus.TOOL_ERROR,
                    "原请求已中断，请核对结果后使用同一提交编号重试。",
                    code="submission_interrupted",
                    retryable=True,
                )
            )
