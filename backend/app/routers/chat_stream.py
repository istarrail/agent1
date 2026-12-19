"""Adapt a chat stream to the plain text or versioned SSE transport."""

import asyncio
import json
from contextlib import suppress

from fastapi.responses import StreamingResponse

from app.agent.contracts import AgentResult, AgentStatus, stream_results
from app.agent.observability import progress_sink
from app.agent.observability import trace_id as log_trace_id
from app.agent.utils.logger_handler import logger


def encode_event(name, **data):
    return f"event: {name}\ndata: {json.dumps({'version': 1, **data}, ensure_ascii=False)}\n\n"


def chat_response(stream, sse: bool, request_id: str, *, publish=None, emit=encode_event):
    if not sse and publish is None:
        return StreamingResponse(stream, media_type="text/plain")

    async def collect(queue):
        outcomes = {}
        token = stream_results.set(outcomes)
        progress_token = progress_sink.set(queue.put_nowait)
        trace_token = log_trace_id.set(request_id)
        try:
            text = "".join([chunk async for chunk in stream])
            result = outcomes.get(text)
            if result is None:
                result = (
                    AgentResult(AgentStatus.SUCCESS, text)
                    if text.strip()
                    else AgentResult(AgentStatus.MODEL_ERROR, "助手没有返回内容，请重试。", retryable=True)
                )
        except Exception:
            logger.exception("[agent] stream failed request=%s", request_id)
            result = AgentResult(AgentStatus.TOOL_ERROR, "请求处理失败，请稍后重试。", retryable=True)
        finally:
            log_trace_id.reset(trace_token)
            progress_sink.reset(progress_token)
            stream_results.reset(token)
            queue.put_nowait(None)
        if publish is not None and not publish.done():
            publish.set_result(result)
        return result

    if not sse:

        async def plain():
            yield (await collect(asyncio.Queue())).message

        return StreamingResponse(plain(), media_type="text/plain")

    async def events():
        yield emit("start", request_id=request_id)
        queue = asyncio.Queue()
        task = asyncio.create_task(collect(queue))
        try:
            while True:
                try:
                    name = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if name is None:
                    break
                yield emit("stage", stage=name)
            result = await task
            payload = result.as_dict()
            if result.data and "itinerary" in result.data:
                payload["message"] = ""
            yield emit("result", result=payload)
            yield emit("done")
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
