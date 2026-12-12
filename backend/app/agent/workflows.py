"""Domain workflows return typed outcomes; tools adapt them to legacy text."""
from __future__ import annotations

import json

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.observability import stage
from app.agent.travel.services.travel_plan_tool import plan_to_frontend, planning_graph


class TravelPlanWorkflow:
    async def execute(self, query: str, *, previous=None, save_draft=None) -> AgentResult:
        initial = {"query": query}
        if previous is not None:
            initial["previous"] = previous
        with stage("travel_plan"):
            state = await planning_graph.ainvoke(initial)
        plan = state["plan"]
        draft = await save_draft(state["constraints"]) if save_draft else None
        payload = plan_to_frontend(plan)
        if payload:
            message = f"⟦PLAN⟧{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}⟦/PLAN⟧"
            status = AgentStatus.PARTIAL if payload["unmet_attractions"] else AgentStatus.SUCCESS
            if draft:
                payload["draft"] = draft
            return AgentResult(status, message=message, data=payload)

        warning = plan.get("warning") or "没有找到可行行程，请调整旅行要求后再试。"
        missing_fields = plan.get("missing_fields", [])
        needs_input = bool(missing_fields or plan.get("needs_input"))
        if draft and previous is None and missing_fields:
            warning = warning.replace("，然后连同原来的旅行要求一起发送。", "。")
        data = {"warning": warning, "missing_fields": missing_fields}
        if draft:
            data["draft"] = draft
        return AgentResult(
            status=AgentStatus.CLARIFICATION if needs_input else AgentStatus.NO_SOLUTION,
            message=warning,
            data=data,
            retryable=False,
            code="missing_constraints" if needs_input else "no_feasible_plan",
        )


class RagWorkflow:
    """Evidence retrieval and answerability are kept behind one typed boundary."""

    def __init__(self, service):
        self.service = service

    async def execute(self, query: str) -> AgentResult:
        from app.agent.travel.services.rag_evidence import NO_EVIDENCE, NO_LIVE_DATA

        with stage("rag_retrieve_answer"):
            answer = await self.service.rag_summary(query)
        if answer in (NO_EVIDENCE, NO_LIVE_DATA):
            return AgentResult(
                AgentStatus.NO_SOLUTION,
                message=answer,
                retryable=False,
                code="insufficient_evidence",
            )
        return AgentResult(AgentStatus.SUCCESS, message=answer)
