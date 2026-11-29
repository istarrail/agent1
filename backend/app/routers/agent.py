import json
from time import perf_counter
from hashlib import sha256
from uuid import uuid4

from app.core.token import AuthHandler
from fastapi import APIRouter, Depends, Header
from app.config.db_config import AsyncSession
from app.core.dependencies import get_session
from app.crud.cities import CitiesRepository
from app.services.cities import CitiesService
from app.agent.tracord_agent import TracordAgent
from app.agent.contracts import AgentResult, AgentStatus, legacy_message, stream_results
from app.agent.middleware import request_id as log_request_id
from app.agent.observability import trace_id as log_trace_id
from app.agent.travel.tools.travel_plan import run_travel_plan
from app.agent.utils.logger_handler import logger
from app.schemas.agent import ChatRequest
from fastapi.responses import StreamingResponse
from app.crud.trips import TripsRepository
from app.services.trips import TripsService
from app.crud.bills import BillsRepository
from app.services.bills import BillsService
from app.services.smart_billing import SmartBillingService
from app.crud.notes import NotesRepository

router = APIRouter(prefix="/agent", tags=["agent"])


def _event(name, **data):
    return f"event: {name}\ndata: {json.dumps({'version': 1, **data}, ensure_ascii=False)}\n\n"


def _chat_response(stream, sse: bool, request_id: str):
    if not sse:
        return StreamingResponse(stream, media_type="text/plain")

    async def events():
        outcomes = {}
        token = stream_results.set(outcomes)
        try:
            yield _event("start", request_id=request_id)
            text = "".join([chunk async for chunk in stream])
            result = outcomes.get(text)
            if result is None:
                result = (AgentResult(AgentStatus.SUCCESS, text) if text.strip() else
                          AgentResult(AgentStatus.MODEL_ERROR, "助手没有返回内容，请重试。", retryable=True))
        except Exception:
            logger.exception("[agent] stream failed request=%s", request_id)
            result = AgentResult(AgentStatus.TOOL_ERROR, "请求处理失败，请稍后重试。", retryable=True)
        finally:
            stream_results.reset(token)

        payload = result.as_dict()
        if result.data and "itinerary" in result.data:
            payload["message"] = ""
        yield _event("result", result=payload)
        yield _event("done")

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat")
async def chat(
    request: ChatRequest,
    session: AsyncSession = Depends(get_session),
    user_id: int = Depends(AuthHandler().auth_access_denpendency),
    accept: str = Header(default=""),
):
    sse = any(value.strip() == "text/event-stream" for value in accept.split(","))
    request_id = str(request.request_id or uuid4())
    if request.mode == "travel_plan":
        async def plan_stream():
            started = perf_counter()
            try:
                yield await run_travel_plan(request.query)
            except Exception:
                logger.exception("[planning] request failed")
                yield legacy_message(AgentResult(
                    AgentStatus.TOOL_ERROR, "旅行规划服务暂时不可用，请稍后再试。", retryable=True,
                ))
            finally:
                logger.info("[planning] direct_total_ms=%.1f", (perf_counter() - started) * 1000)

        return _chat_response(plan_stream(), sse, request_id)

    billing = SmartBillingService(
        session, user_id, request_id,
        sha256(request.query.encode("utf-8")).hexdigest(),
    )
    if request.request_id and (reply := await billing.replay()):
        async def replay_stream():
            yield reply

        return _chat_response(replay_stream(), sse, request_id)

    cities_repo = CitiesRepository(session=session)
    trips_repo = TripsRepository(session=session)
    bills_repo = BillsRepository(session=session)
    notes_repo = NotesRepository(session=session)
    city_service = CitiesService(cities_repo, trips_repo, bills_repo, notes_repo)
    trip_service = TripsService(trips_repo, bills_repo, notes_repo)
    bill_service = BillsService(bills_repo, trips_repo)

    agent = TracordAgent(
        city_service = city_service,
        trip_service = trip_service,
        bill_service = bill_service,
        user_id = user_id,
        billing=billing,
    )
    agent.mode = request.mode

    async def chat_stream():
        token = log_request_id.set(billing.request_id)
        trace_token = log_trace_id.set(billing.request_id)
        try:
            async for chunk in agent.execute_stream(request.query):
                yield chunk
        finally:
            log_trace_id.reset(trace_token)
            log_request_id.reset(token)

    return _chat_response(chat_stream(), sse, request_id)
