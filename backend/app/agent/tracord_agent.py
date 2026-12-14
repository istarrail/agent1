from typing import Annotated
from time import perf_counter
from httpx import TimeoutException
from langchain.agents import create_agent
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from openai import APITimeoutError
from requests.exceptions import Timeout as RequestsTimeout
from app.agent.model.factory import supervisor_model
from app.agent.utils.prompt_loader import load_prompt
from app.agent.utils.logger_handler import logger
from app.agent.middleware import (
    log_before_model, monitor_tool, force_tool_choice,
    harness_route, ANSWER_PREFIX, FAIL_PREFIX, GIVE_UP_MSG,
)
from app.agent.operation.agent import build_operation_agent
from app.agent.travel.agent import build_travel_agent
from app.agent.chat.agent import build_chat_agent
from app.agent.results import unpack
from app.agent.contracts import AgentResult, AgentStatus, legacy_message
from app.agent.router import IntentRouter, Intent
from app.agent.observability import report_progress, report_recovery, stage

# 递归上限：超过就判定死循环，强制停止
RECURSION_LIMIT = 8
CHILD_TIMEOUTS = (TimeoutError, TimeoutException, APITimeoutError, RequestsTimeout)
SUPERVISOR_AGENTS = frozenset({"travel_agent", "operation_agent", "chat_agent"})


class OperationToolGuard(AsyncCallbackHandler):
    run_inline = True

    def __init__(self):
        self.started = False

    async def on_tool_start(self, serialized, input_str, **kwargs):
        self.started = True


async def invoke_child(agent, query, name, *, retry_timeout) -> tuple[dict | None, str | AgentResult]:
    config = {"recursion_limit": RECURSION_LIMIT}
    guard = None
    if name == "operation_agent":
        guard = OperationToolGuard()
        config["callbacks"] = [guard]

    for attempt in range(2 if retry_timeout else 1):
        try:
            state = await agent.ainvoke(
                {"messages": [{"role": "user", "content": query}]},
                config=config,
            )
            return state, ""
        except Exception as error:
            if guard is not None and guard.started:
                logger.warning("[agent] child=%s result=operation_outcome_unknown", name)
                return None, AgentResult(
                    AgentStatus.TOOL_ERROR,
                    "业务工具已开始执行，暂时无法确认结果。请先查看账单或城市记录，确认后再决定是否重新提交。",
                    code="operation_outcome_unknown",
                )
            if retry_timeout and isinstance(error, CHILD_TIMEOUTS):
                if attempt == 0:
                    logger.warning("[agent] child=%s result=retry_timeout", name)
                    report_recovery("child_timeout_retry")
                    continue
                logger.warning("[agent] child=%s result=timeout_exhausted", name)
                return None, "child_timeout"
            logger.error("[agent] child=%s error=%s", name, type(error).__name__)
            return None, "child_error"


def build_supervisor_tools(travel_agent, operation_agent, chat_agent, exclude=None, use_harness=True, *, retry_child_timeouts=True):
    """创建 supervisor 的 3 个子 agent 工具。exclude: 要摘掉的子助手名集合
    (如 {"travel_agent"}), harness 重启时用它堵死再选同一条错路的可能。

    传 None 也能拿到工具定义（供 scripts/gen_finetune_data.py 提取 tool 描述用），
    因为 name/description/args_schema 来自 @tool 装饰器，不依赖 agent 实例。
    """
    def _first_user_query(state: dict) -> str:
        """从 state 取用户原始输入：统一走 InjectedState，避免模型转述失真"""
        msgs = state.get("messages", [])
        return msgs[0].content if msgs else ""

    def _is_fail(text: str) -> bool:
        """验收空回复与结构化失败状态，避免误判正常的自然语言回答。"""
        if not text or not text.strip():
            return True
        result = unpack(text)
        return result is not None and result.get('ok') is False

    async def _run_subagent(agent, query: str, name: str) -> tuple[bool, str]:
        """把用户原话丢给子 agent，返回 (是否成功, 最终回复)。
        异常也转成失败，交给 harness 折返，而不是炸掉整条链路。
        """
        started = perf_counter()
        try:
            result, error = await invoke_child(
                agent, query, name, retry_timeout=use_harness and retry_child_timeouts,
            )
            if result is None:
                # Return the typed uncertainty without letting the supervisor reroute it.
                if isinstance(error, AgentResult):
                    return True, legacy_message(error)
                return False, error
            msgs = result.get("messages", [])
            text = msgs[-1].content if msgs else ""
            for msg in msgs:
                if getattr(msg, 'type', None) == 'tool':
                    payload = unpack(msg.content)
                    if payload and not payload['ok']:
                        return False, payload['code']
                    if getattr(msg, 'status', None) == 'error':
                        return False, 'tool_error'
        except Exception as e:
            logger.error("[agent] child_error type=%s", type(e).__name__)
            return False, "child_error"
        finally:
            logger.info("[agent] child_ms=%.1f", (perf_counter() - started) * 1000)
        return not _is_fail(text), text

    def _wrap_result(ok: bool, agent_name: str, text: str) -> str:
        """把子agent结果包成 harness 标记: 成功直出 / 失败带原因折返"""
        if ok:
            return ANSWER_PREFIX + text if use_harness else text
        return f"{FAIL_PREFIX}{agent_name}::{text[:100]}"

    @tool(description="处理旅行规划、行程推荐、攻略", return_direct=not use_harness)
    async def travel_agent_tool(state: Annotated[dict, InjectedState()]) -> str:
        ok, text = await _run_subagent(travel_agent, _first_user_query(state), "travel_agent")
        return _wrap_result(ok, "travel_agent", text)

    @tool(description="处理记账、点亮城市、查账单", return_direct=not use_harness)
    async def operation_agent_tool(state: Annotated[dict, InjectedState()]) -> str:
        ok, text = await _run_subagent(operation_agent, _first_user_query(state), "operation_agent")
        return _wrap_result(ok, "operation_agent", text)

    @tool(description="处理闲聊、日常对话", return_direct=not use_harness)
    async def chat_agent_tool(state: Annotated[dict, InjectedState()]) -> str:
        ok, text = await _run_subagent(chat_agent, _first_user_query(state), "chat_agent")
        return _wrap_result(ok, "chat_agent", text)

    tools = [travel_agent_tool, operation_agent_tool, chat_agent_tool]
    if exclude:
        # 工具名 = 子助手名 + "_tool"
        bad = {n + "_tool" for n in exclude}
        tools = [t for t in tools if t.name not in bad]
    return tools


class TracordAgent:
    def __init__(self, city_service, trip_service, bill_service, user_id: int, *, model=None, children=None, harness=True, billing=None, retry_child_timeouts=True):
        self.model = model or supervisor_model
        self.harness = harness
        self.retry_child_timeouts = retry_child_timeouts
        children = children or {}
        self.travel_agent = children.get('travel') or build_travel_agent()
        self.operation_agent = children.get('operation') or build_operation_agent(
            city_service, trip_service, bill_service, user_id, billing=billing,
        )
        self.chat_agent = children.get('chat') or build_chat_agent()
        self.intent_router = IntentRouter()
        # 完整版 supervisor(三个子助手都在), 供直接调用; 生产链路走 execute_stream
        self.supervisor = self._make_supervisor()

    def _make_supervisor(self, exclude=None):
        """构建 supervisor。exclude=失败子助手集合: 摘掉对应工具,
        重启后模型想再选同一条错路也选不了。"""
        return create_agent(
            model=self.model,
            tools=build_supervisor_tools(
                self.travel_agent, self.operation_agent, self.chat_agent, exclude,
                use_harness=self.harness, retry_child_timeouts=self.retry_child_timeouts,
            ),
            system_prompt=load_prompt("intent"),
            middleware=[log_before_model, monitor_tool, force_tool_choice] + ([harness_route] if self.harness else []),
        )

    async def execute_stream(self, query: str):
        """harness 主循环:
        正常 → 答案直出;
        某个子助手失败 → 摘掉它、重开一轮全新对话让模型重选
          (每轮对模型都是最熟悉的单轮形态, 不会复读; 工具被摘, 错路走不了第二次);
        travel+operation 都失败 → 固定话术收尾, 不让 chat 硬接业务问题。
        """
        router = getattr(self, "intent_router", IntentRouter())
        decision = router.classify(query, getattr(self, "mode", "chat"))
        report_progress("routing")
        direct_routes = {
            Intent.TRAVEL_PLAN: "travel_agent",
            Intent.TRAVEL_RAG: "travel_agent",
            Intent.BILLING: "operation_agent",
            Intent.BILL_QUERY: "operation_agent",
            Intent.CITY_OPERATION: "operation_agent",
            Intent.CHAT: "chat_agent",
        }
        direct_name = direct_routes.get(decision.intent)
        direct_agent = getattr(self, direct_name, None) if direct_name else None
        if decision.confidence >= 0.9 and direct_agent is not None:
            started = perf_counter()
            with stage("child_agent", decision.intent.value):
                ok, text = await self._run_direct(direct_agent, query, direct_name)
            logger.info("[agent] route=%s confidence=%.2f direct_ms=%.1f status=%s",
                        decision.intent.value, decision.confidence,
                        (perf_counter() - started) * 1000, "success" if ok else "failure")
            if ok:
                yield text
            else:
                yield legacy_message(AgentResult(AgentStatus.TOOL_ERROR, GIVE_UP_MSG, retryable=True))
            return

        failed = set()
        harness = getattr(self, "harness", True)
        invalid_retries = 0
        for attempt in range(3 if harness else 1):
            if attempt:
                report_recovery("supervisor_reselection")
            started = perf_counter()
            try:
                with stage("supervisor", decision.intent.value):
                    result = await self._make_supervisor(exclude=set(failed)).ainvoke(
                        {"messages": [{"role": "user", "content": query}]},
                        config={"recursion_limit": RECURSION_LIMIT},
                    )
            except Exception as e:
                # 工具执行异常(如本地模型上下文溢出 500) → 友好提示, 不让流中断
                logger.error("[agent] execution_error type=%s", type(e).__name__)
                yield legacy_message(AgentResult(
                    AgentStatus.MODEL_ERROR, "抱歉，处理时出了点问题，可能是输入过长，请简化后重试。",
                    retryable=True,
                ))
                return
            logger.info("[agent] attempt=%s supervisor_and_child_ms=%.1f",
                        attempt + 1, (perf_counter() - started) * 1000)
            messages = result.get("messages", [])
            calls = [
                call for message in messages if isinstance(message, AIMessage)
                for call in message.tool_calls
            ]
            receipts = [message for message in messages if isinstance(message, ToolMessage)]
            if len(calls) != 1 or len(receipts) != 1 or not self._valid_route_receipt(calls[0], receipts[0], failed):
                if harness and not calls and not receipts and invalid_retries == 0 and attempt < 2:
                    invalid_retries += 1
                    report_recovery("invalid_route_retry")
                    continue
                yield legacy_message(AgentResult(
                    AgentStatus.MODEL_ERROR, "暂时无法确认助手已执行请求，请重新描述你的需求。",
                    code="invalid_route", retryable=not calls and not receipts,
                ))
                return

            answer = receipts[0].content
            name = calls[0]["name"].removesuffix("_tool")
            if not harness and not answer.startswith(f"{FAIL_PREFIX}{name}::") and answer.strip():
                yield answer
                return
            if answer.startswith(ANSWER_PREFIX):
                yield answer[len(ANSWER_PREFIX):]
                return
            if not answer.startswith(f"{FAIL_PREFIX}{name}::"):
                yield legacy_message(AgentResult(AgentStatus.TOOL_ERROR, GIVE_UP_MSG, code="invalid_tool_result"))
                return
            if not harness:
                break
            failed.add(name)
            logger.warning(f"[execute_stream] 第{attempt + 1}轮 {name} 失败, 摘掉后重开")
            if {"travel_agent", "operation_agent"} <= failed:
                break
        yield legacy_message(AgentResult(AgentStatus.TOOL_ERROR, GIVE_UP_MSG, retryable=harness))

    @staticmethod
    def _valid_route_receipt(call, receipt: ToolMessage, excluded: set[str]) -> bool:
        name = call["name"].removesuffix("_tool")
        return (
            name in SUPERVISOR_AGENTS and name not in excluded and call["name"] == f"{name}_tool"
            and bool(call.get("id")) and call["id"] == receipt.tool_call_id
            and receipt.name == call["name"] and receipt.status == "success"
            and isinstance(receipt.content, str)
        )

    async def _run_direct(self, agent, query: str, name: str) -> tuple[bool, str]:
        """Run a high-confidence route without an unnecessary supervisor turn."""
        try:
            result, error = await invoke_child(
                agent, query, name, retry_timeout=self.harness and self.retry_child_timeouts,
            )
            if result is None:
                if isinstance(error, AgentResult):
                    return True, legacy_message(error)
                return False, error
            messages = result.get("messages", [])
            text = messages[-1].content if messages else ""
            if not text or not text.strip():
                return False, ""
            for message in messages:
                if getattr(message, "type", None) == "tool":
                    payload = unpack(message.content)
                    if payload and payload.get("ok") is False:
                        return False, payload.get("message", "tool_error")
                    if getattr(message, "status", None) == "error":
                        return False, "tool_error"
            payload = unpack(text)
            if payload:
                return bool(payload.get("ok")), payload.get("message", text)
            return True, text
        except Exception as error:
            logger.error("[agent] direct_route_error type=%s", type(error).__name__)
            return False, "child_error"
