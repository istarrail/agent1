"""Domain workflows return typed outcomes; tools adapt them to legacy text."""
from __future__ import annotations

import json
import asyncio
from time import monotonic

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.observability import stage
from app.agent.travel.services.travel_plan_tool import REQUEST_LIMIT, plan_to_frontend, planning_graph


class TravelPlanWorkflow:
    async def execute(self, query: str, *, previous=None, save_draft=None) -> AgentResult:
        initial = {"query": query, "deadline": monotonic() + REQUEST_LIMIT}
        if previous is not None:
            initial["previous"] = previous
        with stage("travel_plan"):
            try:
                async with asyncio.timeout(REQUEST_LIMIT):
                    state = await planning_graph.ainvoke(initial)
            except TimeoutError:
                return AgentResult(AgentStatus.TOOL_ERROR, message="规划处理超时，请稍后重试。",
                                   code="planning_timeout", retryable=True)
        plan = state["plan"]
        payload = plan_to_frontend(plan)
        if payload:
            message = f"⟦PLAN⟧{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}⟦/PLAN⟧"
            status = AgentStatus.PARTIAL if payload["unmet_attractions"] else AgentStatus.SUCCESS
            result = AgentResult(status, message=message, data=payload)
        else:
            warning = plan.get("warning") or "没有找到可行行程，请调整旅行要求后再试。"
            missing_fields = plan.get("missing_fields", [])
            needs_input = bool(missing_fields or plan.get("needs_input"))
            if save_draft and previous is None and missing_fields:
                warning = warning.replace("，然后连同原来的旅行要求一起发送。", "。")
            failure_code = plan.get("failure_code")
            result = AgentResult(
                status=(AgentStatus.CLARIFICATION if needs_input else
                        AgentStatus.TOOL_ERROR if failure_code else AgentStatus.NO_SOLUTION),
                message=warning,
                data={"warning": warning, "missing_fields": missing_fields,
                      "source_issues": plan.get("source_issues", [])},
                code="missing_constraints" if needs_input else failure_code or "no_feasible_plan",
                retryable=failure_code == "planning_data_unavailable",
            )
        if save_draft and result.status is not AgentStatus.TOOL_ERROR:
            return await save_draft(state["constraints"], result)
        return result


class RagWorkflow:
    """Evidence retrieval and answerability are kept behind one typed boundary."""

    def __init__(self, service):
        self.service = service

    async def execute(self, query: str) -> AgentResult:
        with stage("rag_retrieve_answer"):
            answer, citations = await self.service.retrieve_answer(query)
        if not citations:
            return AgentResult(
                AgentStatus.NO_SOLUTION,
                message=answer,
                retryable=False,
                code="insufficient_evidence",
            )
        return AgentResult(AgentStatus.SUCCESS, message=answer, citations=citations)
