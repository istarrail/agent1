import asyncio
import json
import re
from hashlib import sha256
from time import perf_counter
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException

from app.agent.contracts import AgentResult, AgentStatus, legacy_message, stream_results
from app.agent.middleware import request_id as log_request_id
from app.agent.observability import trace_id as log_trace_id
from app.agent.operation.tools.bills import bill_tools
from app.agent.operation.tools.cities import city_tools
from app.agent.operation.tools.smart_bill import commit_bills
from app.agent.results import unpack
from app.agent.router import Intent, IntentRouter
from app.agent.tracord_agent import TracordAgent
from app.agent.travel.services.planning_revision import looks_like_revision
from app.agent.travel.tools.rag import run_rag
from app.agent.travel.tools.travel_plan import planning_runner, run_travel_plan
from app.agent.utils.logger_handler import logger
from app.config.db_config import AsyncSession
from app.core.dependencies import get_session
from app.core.token import AuthHandler
from app.crud.bills import BillsRepository
from app.crud.cities import CitiesRepository
from app.crud.notes import NotesRepository
from app.crud.trips import TripsRepository
from app.routers.chat_stream import chat_response
from app.routers.chat_stream import encode_event as _event
from app.schemas.agent import ChatRequest
from app.services.billing_amounts import normalize_money
from app.services.billing_batches import parse_batch
from app.services.billing_guide import verified_guide
from app.services.billing_intents import decompose, explicit_items, requested_categories
from app.services.billing_memory import Addition
from app.services.bills import BillsService
from app.services.chat_submissions import Submission, share_submission
from app.services.cities import CitiesService
from app.services.planning_drafts import PlanningDraftStore
from app.services.smart_billing import SmartBillingService, billing_cities
from app.services.trips import TripsService

router = APIRouter(prefix="/agent", tags=["agent"])
_authenticate = AuthHandler().auth_access_denpendency


async def _submission(request: ChatRequest, user_id: int = Depends(_authenticate)):
    async with share_submission(request, user_id) as submission:
        yield submission


# A supervisor can select any child. A plain-text claim never proves a write.
_BILL_CLAIM = re.compile(
    r"(?:已|成功|帮你|为你|给你).{0,16}(?:记账|记了|记下|记好|记入|入账|登记|记录).{0,12}(?:账|消费|支出|笔|元|开销|费用)"
    r"|(?:账单|消费|支出|开销).{0,8}(?:已|成功).{0,6}(?:记|录|保存|添加)"
    r"|(?:已|成功|帮您|帮你).{0,10}(?:记账|入账|记上|记下|记好)|(?:记账|入账)(?:成功|完成|了)"
)


_LOOKUP = re.compile(
    r"(?:查|看看|列出|显示|核对|统计|告诉我).{0,18}(?:账单|消费|花费|开销|支出|账本)"
    r"|(?:花了|花费|消费了|支出|开销|账单|总计|合计).{0,5}多少|查账"
)
_LIGHT_REQUEST = re.compile(
    r"(?:请|麻烦)?(?:帮我|替我)?(?:同时)?(?:点亮(?:城市)?(?P<direct>.+)|把(?P<object>.+?)点亮)"
    r"|(?:我)?(?:曾经)?去过(?P<visited>.+?)[，,](?:请)?(?:帮我)?(?:同时点亮这两个城市|点亮|记录一下|记下)"
)
_LIGHT_CLAIM = re.compile(r"(?:已|成功|帮你|为你|给你).{0,16}点亮|点亮.{0,12}(?:成功|完成|了|啦)")
_WRITE = re.compile(r"记账|记一笔|记一下|记上|记下|记了|入账|登记|添到账本|算进|开销|花了|用了|付了")


def _chat_response(stream, sse: bool, request_id: str, *, publish=None):
    return chat_response(stream, sse, request_id, publish=publish, emit=_event)


@router.post("/chat")
async def chat(
    request: ChatRequest,
    session: AsyncSession = Depends(get_session),
    user_id: int = Depends(_authenticate),
    accept: str = Header(default=""),
    submission: Annotated[Submission | None, Depends(_submission)] = None,
):
    sse = any(value.strip() == "text/event-stream" for value in accept.split(","))
    request_id = str(request.request_id or uuid4())
    remembers = request.remember_plan or request.thread_id is not None
    if (request.thread_id is None) != (request.revision is None):
        raise HTTPException(422, "续改规划需要同时提供草稿编号和版本。")
    if remembers and not sse:
        raise HTTPException(422, "草稿续改需要 SSE。")
    if submission and not submission.owner:

        async def follow():
            yield legacy_message(await asyncio.shield(submission.outcome))

        return _chat_response(follow(), sse, request_id)

    def respond(stream):
        return _chat_response(stream, sse, request_id, publish=submission.outcome if submission else None)

    store = PlanningDraftStore(session, user_id)
    thread_id = str(request.thread_id) if request.thread_id else None
    query_hash = sha256(
        request.model_dump_json(exclude={"request_id", "billing_ref"}).encode("utf-8")
    ).hexdigest()

    async def replay_stream(receipt):
        yield legacy_message(receipt)

    if remembers and request.request_id and (receipt := await store.replay(request_id, query_hash)):
        return respond(replay_stream(receipt))

    previous = None
    if thread_id:
        try:
            previous = await store.load(thread_id, request.revision)
        except HTTPException as error:
            # An identical request can commit between the receipt lookup and the version check.
            if error.status_code == 409 and request.request_id:
                if receipt := await store.replay(request_id, query_hash):
                    return respond(replay_stream(receipt))
            raise

    async def save_draft(constraints, result):
        return await store.complete(
            constraints,
            result,
            thread_id=thread_id,
            revision=request.revision,
            previous=previous,
            request_id=request_id,
            query_hash=query_hash,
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
            yield legacy_message(
                AgentResult(
                    AgentStatus.TOOL_ERROR,
                    "旅行规划服务暂时不可用，请稍后再试。",
                    retryable=True,
                )
            )
        finally:
            logger.info("[planning] direct_total_ms=%.1f", (perf_counter() - started) * 1000)

    decision = IntentRouter().classify(request.query)
    billing_ref = str(request.billing_ref) if request.billing_ref else None
    submission_text = json.dumps([request.query, billing_ref]) if billing_ref else request.query
    billing = SmartBillingService(
        session,
        user_id,
        request_id,
        sha256(submission_text.encode("utf-8")).hexdigest(),
        billing_ref=billing_ref,
    )
    if request.request_id and (receipt := await billing.replay_result()):
        return respond(replay_stream(receipt))

    batch = parse_batch(request.query) if request.mode == "chat" else None
    if isinstance(batch, AgentResult):
        return respond(replay_stream(batch))
    if batch:

        async def batch_stream():
            for city, item in batch:
                billing.stage(city, [item])
            yield await commit_bills(billing, request.query)

        return respond(batch_stream())

    mixed = decompose(request.query) if request.mode == "chat" else None
    if isinstance(mixed, AgentResult):
        return respond(replay_stream(mixed))
    if mixed:

        async def mixed_stream():
            guide = await verified_guide(*mixed.guide, retrieve=run_rag) if mixed.guide else None
            yield await commit_bills(billing, mixed.clause, plan=mixed, guide=guide)

        return respond(mixed_stream())

    continue_plan = thread_id is not None and (
        decision.intent is Intent.SUPERVISOR
        and looks_like_revision(request.query)
        or bool(re.search(r"改去|换去|人数.{0,5}(?:改回|恢复)", request.query))
    )
    if (
        request.mode == "travel_plan"
        or continue_plan
        or (remembers and decision.intent is Intent.TRAVEL_PLAN)
    ):
        return respond(plan_stream())

    if decision.intent is Intent.TRAVEL_RAG and decision.confidence >= 0.9:

        async def guide_stream():
            try:
                yield legacy_message(await run_rag(request.query))
            except Exception:
                logger.exception("[rag] request failed")
                yield legacy_message(
                    AgentResult(
                        AgentStatus.TOOL_ERROR,
                        "攻略服务暂时不可用，请稍后再试。",
                        retryable=True,
                    )
                )

        return respond(guide_stream())

    cities_repo = CitiesRepository(session=session)
    trips_repo = TripsRepository(session=session)
    bills_repo = BillsRepository(session=session)
    notes_repo = NotesRepository(session=session)
    city_service = CitiesService(cities_repo, trips_repo, bills_repo, notes_repo)
    trip_service = TripsService(trips_repo, bills_repo, notes_repo)
    bill_service = BillsService(bills_repo, trips_repo)

    query = request.query
    cities = billing_cities(query)
    if re.search(r"先问我|先跟我确认|先找我确认|先让我确认", query):
        return respond(
            replay_stream(
                AgentResult(
                    AgentStatus.CLARIFICATION,
                    "尚未操作。请确认消费城市、项目和金额。",
                    code="confirmation_required",
                )
            )
        )

    if not cities and (billing_ref or re.search(r"上一笔|前一笔|上笔|那笔|第.+个城市", query)):
        reference = await billing.memory.resolve(query)
        if isinstance(reference, AgentResult):
            return respond(replay_stream(reference))
        if isinstance(reference, Addition):

            async def append_stream():
                billing.addition = reference
                billing.stage(reference.city, [reference.item])
                yield await commit_bills(billing, reference.city + "，" + query)

            return respond(append_stream())

    categories = requested_categories(query)
    if (
        decision.intent is Intent.BILL_QUERY
        or _LOOKUP.search(query)
        or (categories and re.search(r"查一下|查询|统计|多少|合计|总额", query) and (cities or billing_ref))
    ):
        if len(cities) != 1:
            return respond(
                replay_stream(
                    AgentResult(
                        AgentStatus.CLARIFICATION,
                        "请说明要查询哪个城市的账单。",
                        code="bill_query_city_required",
                    )
                )
            )

        async def lookup_stream():
            city = next(iter(cities))
            tool = bill_tools(bill_service, trip_service, user_id, categories=categories)
            message = await tool.ainvoke({"city_name": city})
            error = unpack(message)
            if error:
                yield legacy_message(
                    AgentResult(AgentStatus.TOOL_ERROR, error["message"], code=error["code"])
                )
            else:
                yield legacy_message(
                    AgentResult(
                        AgentStatus.SUCCESS,
                        f"{city}最近一次旅行：{message}",
                        data={"city": city, "source": "get_bills"},
                    )
                )

        return respond(lookup_stream())

    if "点亮" in query or ("去过" in query and cities and re.search(r"记录|记下|标记", query)):
        match = _LIGHT_REQUEST.fullmatch(query.strip().rstrip("。！!"))
        names = re.split(r"[、，,和及\s]+", next(v for v in match.groups() if v)) if match else []
        if not cities or set(names) != cities:
            return respond(
                replay_stream(
                    AgentResult(
                        AgentStatus.CLARIFICATION,
                        "本次没有点亮城市。需要点亮时，请明确指定城市。",
                        code="city_confirmation_required",
                    )
                )
            )

        async def lighting_stream():
            light, _ = city_tools(city_service, user_id)
            message = await light.ainvoke({"city_names": list(dict.fromkeys(names))})
            error = unpack(message)
            if error:
                yield legacy_message(
                    AgentResult(AgentStatus.TOOL_ERROR, error["message"], code=error["code"])
                )
            else:
                yield message

        return respond(lighting_stream())

    model_query = query
    if _WRITE.search(query) and re.search(r"元|块|￥|¥", query):
        if not cities:
            return respond(
                replay_stream(
                    AgentResult(
                        AgentStatus.CLARIFICATION,
                        "记账未完成，请明确消费所在的城市。",
                        code="billing_city_required",
                    )
                )
            )
        try:
            normalized = normalize_money(query)
            if len(cities) == 1:
                city = next(iter(cities))
                if items := explicit_items(normalized, city):

                    async def item_stream():
                        billing.stage(city, items)
                        yield await commit_bills(billing, query)

                    return respond(item_stream())
            if re.search(r"[零〇一二两三四五六七八九十百千][元块]|[角毛分]", query):
                model_query = normalized
            if (
                decision.intent is Intent.SUPERVISOR
                and re.search(r"帮忙记|帮我记|麻烦记|替我登记|记账|记一笔|记下", query)
                and not re.search(r"别|不|假设|如果|举例|先问|[?？]|如何|怎么|是否|吗", query)
            ):
                model_query = "记账：" + normalized
        except HTTPException as error:
            return respond(
                replay_stream(
                    AgentResult(
                        AgentStatus.CLARIFICATION,
                        f"记账未完成：{error.detail}。",
                        code="billing_rejected",
                    )
                )
            )

    agent = TracordAgent(
        city_service=city_service,
        trip_service=trip_service,
        bill_service=bill_service,
        user_id=user_id,
        billing=billing,
    )
    agent.mode = request.mode

    plan_lock = asyncio.Lock()
    plan_reply = None

    async def run_remembered_plan(query: str) -> str:
        nonlocal plan_reply

        async def save_new_draft(constraints, result):
            return await store.complete(
                constraints,
                result,
                thread_id=None,
                revision=None,
                previous=None,
                request_id=request_id,
                query_hash=query_hash,
            )

        async with plan_lock:
            if plan_reply is None:
                plan_reply = await run_travel_plan(query, save_draft=save_new_draft)
            return plan_reply

    async def chat_stream():
        token = log_request_id.set(billing.request_id)
        trace_token = log_trace_id.set(billing.request_id)
        plan_token = planning_runner.set(run_remembered_plan if remembers else None)
        # Plain-text clients also need the typed outcome to abort failed batches.
        result_token = stream_results.set({}) if stream_results.get() is None else None
        try:
            text = "".join([chunk async for chunk in agent.execute_stream(model_query)])
            outcome = (stream_results.get() or {}).get(text)
            if outcome and not outcome.ok:
                yield text
            elif billing.pending:
                yield await commit_bills(billing, request.query)
            elif _LIGHT_CLAIM.search(text):
                yield legacy_message(
                    AgentResult(
                        AgentStatus.TOOL_ERROR,
                        "未确认点亮操作，请核对城市记录。",
                        code="city_receipt_missing",
                    )
                )
            elif IntentRouter.needs_bill_receipt(
                model_query, IntentRouter().classify(model_query).intent
            ) or (decision.intent is Intent.SUPERVISOR and not outcome and _BILL_CLAIM.search(text)):
                yield await billing.replay() or legacy_message(
                    AgentResult(
                        AgentStatus.TOOL_ERROR,
                        "未确认账单写入。请核对消费记录，或使用同一次提交重试。",
                        code="billing_receipt_missing",
                        retryable=True,
                    )
                )
            else:
                yield text
        finally:
            if result_token is not None:
                stream_results.reset(result_token)
            planning_runner.reset(plan_token)
            log_trace_id.reset(trace_token)
            log_request_id.reset(token)

    return respond(chat_stream())
