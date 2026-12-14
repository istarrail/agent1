import asyncio
import json
from contextlib import suppress
from time import perf_counter
from hashlib import sha256
from uuid import uuid4

from app.core.token import AuthHandler
from fastapi import APIRouter, Depends, Header, HTTPException
from app.config.db_config import AsyncSession
from app.core.dependencies import get_session
from app.crud.cities import CitiesRepository
from app.services.cities import CitiesService
from app.agent.tracord_agent import TracordAgent
from app.agent.contracts import AgentResult, AgentStatus, legacy_message, stream_results
from app.agent.middleware import request_id as log_request_id
from app.agent.observability import progress_sink, trace_id as log_trace_id
from app.agent.router import Intent, IntentRouter
from app.agent.travel.services.planning_revision import looks_like_revision
from app.agent.travel.tools.travel_plan import planning_runner, run_travel_plan
from app.agent.travel.tools.rag import run_rag
from app.agent.utils.logger_handler import logger
from app.schemas.agent import ChatRequest
from fastapi.responses import StreamingResponse
from app.crud.trips import TripsRepository
from app.services.trips import TripsService
from app.crud.bills import BillsRepository
from app.services.bills import BillsService
from app.services.smart_billing import SmartBillingService
from app.services.planning_drafts import PlanningDraftStore
from app.crud.notes import NotesRepository

router = APIRouter(prefix="/agent", tags=["agent"])


def _event(name, **data):
    return f"event: {name}\ndata: {json.dumps({'version': 1, **data}, ensure_ascii=False)}\n\n"


def _chat_response(stream, sse: bool, request_id: str):
    if not sse:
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
                result = (AgentResult(AgentStatus.SUCCESS, text) if text.strip() else
                          AgentResult(AgentStatus.MODEL_ERROR, "助手没有返回内容，请重试。", retryable=True))
        except Exception:
            logger.exception("[agent] stream failed request=%s", request_id)
            result = AgentResult(AgentStatus.TOOL_ERROR, "请求处理失败，请稍后重试。", retryable=True)
        finally:
            log_trace_id.reset(trace_token)
            progress_sink.reset(progress_token)
            stream_results.reset(token)
            queue.put_nowait(None)
        return result

    async def events():
        yield _event("start", request_id=request_id)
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
                yield _event("stage", stage=name)
            result = await task
            payload = result.as_dict()
            if result.data and "itinerary" in result.data:
                payload["message"] = ""
            yield _event("result", result=payload)
            yield _event("done")
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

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
    remembers = request.remember_plan or request.thread_id is not None
    if (request.thread_id is None) != (request.revision is None):
        raise HTTPException(422, "续改规划需要同时提供草稿编号和版本。")
    if remembers and not sse:
        raise HTTPException(422, "草稿续改需要 SSE。")
    store = PlanningDraftStore(session, user_id)
    thread_id = str(request.thread_id) if request.thread_id else None
    query_hash = sha256(request.model_dump_json(exclude={"request_id"}).encode("utf-8")).hexdigest()

    async def replay_stream(receipt):
        yield legacy_message(receipt)

    if remembers and request.request_id and (receipt := await store.replay(request_id, query_hash)):
        return _chat_response(replay_stream(receipt), sse, request_id)

    previous = None
    if thread_id:
        try:
            previous = await store.load(thread_id, request.revision)
        except HTTPException as error:
            # An identical request can commit between the receipt lookup and the version check.
            if error.status_code == 409 and request.request_id:
                if receipt := await store.replay(request_id, query_hash):
                    return _chat_response(replay_stream(receipt), sse, request_id)
            raise

    async def save_draft(constraints, result):
        return await store.complete(
            constraints, result, thread_id=thread_id, revision=request.revision, previous=previous,
            request_id=request_id, query_hash=query_hash,
        )

    async def plan_stream():
        started = perf_counter()
        try:
            kwargs = {"previous": previous, "save_draft": save_draft} if remembers else {}
            yield await run_travel_plan(request.query, **kwargs)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            yield legacy_message(AgentResult(AgentStatus.TOOL_ERROR, error.detail, code="draft_conflict"))
        except Exception:
            logger.exception("[planning] request failed")
            yield legacy_message(AgentResult(
                AgentStatus.TOOL_ERROR, "旅行规划服务暂时不可用，请稍后再试。", retryable=True,
            ))
        finally:
            logger.info("[planning] direct_total_ms=%.1f", (perf_counter() - started) * 1000)

    decision = IntentRouter().classify(request.query)
    continue_plan = thread_id is not None and decision.intent is Intent.SUPERVISOR and looks_like_revision(request.query)
    if request.mode == "travel_plan" or continue_plan or (remembers and decision.intent is Intent.TRAVEL_PLAN):
        return _chat_response(plan_stream(), sse, request_id)

    if decision.intent is Intent.TRAVEL_RAG and decision.confidence >= 0.9:
        async def guide_stream():
            try:
                yield legacy_message(await run_rag(request.query))
            except Exception:
                logger.exception("[rag] request failed")
                yield legacy_message(AgentResult(
                    AgentStatus.TOOL_ERROR, "攻略服务暂时不可用，请稍后再试。", retryable=True,
                ))

        return _chat_response(guide_stream(), sse, request_id)

    billing = SmartBillingService(
        session, user_id, request_id,
        sha256(request.query.encode("utf-8")).hexdigest(),
    )
    if request.request_id and (reply := await billing.replay()):
        async def replay_bill():
            yield reply

        return _chat_response(replay_bill(), sse, request_id)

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

    plan_lock = asyncio.Lock()
    plan_reply = None

    async def run_remembered_plan(query: str) -> str:
        nonlocal plan_reply

        async def save_new_draft(constraints, result):
            return await store.complete(
                constraints, result, thread_id=None, revision=None, previous=None,
                request_id=request_id, query_hash=query_hash,
            )

        async with plan_lock:
            if plan_reply is None:
                plan_reply = await run_travel_plan(query, save_draft=save_new_draft)
            return plan_reply

    async def chat_stream():
        token = log_request_id.set(billing.request_id)
        trace_token = log_trace_id.set(billing.request_id)
        plan_token = planning_runner.set(run_remembered_plan if remembers else None)
        try:
            if decision.intent is Intent.BILLING:
                text = "".join([chunk async for chunk in agent.execute_stream(request.query)])
                if receipt := await billing.replay():
                    yield receipt
                    return
                outcome = (stream_results.get() or {}).get(text)
                if outcome and not outcome.ok:
                    yield text
                else:
                    yield legacy_message(AgentResult(
                        AgentStatus.TOOL_ERROR, "未确认账单写入。请核对消费记录，或使用同一次提交重试。",
                        code="billing_receipt_missing", retryable=True,
                    ))
                return
            async for chunk in agent.execute_stream(request.query):
                yield chunk
        finally:
            planning_runner.reset(plan_token)
            log_trace_id.reset(trace_token)
            log_request_id.reset(token)

    return _chat_response(chat_stream(), sse, request_id)
