"""Deterministic routing for high-confidence requests.

The LLM supervisor remains the fallback for ambiguous requests. Keeping this
classifier small makes routing explainable and easy to evaluate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Intent(StrEnum):
    TRAVEL_PLAN = "travel_plan"
    TRAVEL_RAG = "travel_rag"
    BILLING = "billing"
    CITY_OPERATION = "city_operation"
    BILL_QUERY = "bill_query"
    CHAT = "chat"
    CLARIFICATION = "clarification"
    SUPERVISOR = "supervisor"


@dataclass(frozen=True)
class RouteDecision:
    intent: Intent
    confidence: float
    reason: str


class IntentRouter:
    _plan = re.compile(r"(?:规划|安排|制定|设计).{0,16}(?:行程|旅行|旅游|路线)|规划.{0,12}去.+")
    _bill_query = re.compile(r"^(?:帮我|请)?(?:查(?:看|一下)?|看看).*(?:账单|消费记录)$")
    _billing = re.compile(r"^(?:请|帮我|请帮我)?(?:记一笔|记账[:：，, ]).+")
    _expense_amount = re.compile(r"\d+(?:\.\d{1,2})?\s*(?:块(?:钱)?|元)")
    _expense_write = re.compile(
        r"(?:算到|计入|记到|记入|登记到)(?:[^，。！？；\n]{0,16})(?:开销|支出|消费|账单|旅行)"
        r"|(?:帮我|请)把?[^，。！？；\n]{0,12}(?:记账|记一笔)"
    )
    _city = re.compile(r"^(?:请|帮我|请帮我)?点亮[\u4e00-\u9fff、， ]{1,28}$")
    _rag = re.compile(r"(?:有什么|有哪些|介绍一下|推荐).{0,14}(?:景点|美食)|(?:开放时间|实时余票|天气).*[？?]$")
    _chat = re.compile(r"^(你好|您好|嗨|hello|hi|谢谢|再见)[！!。,. ]*$", re.I)

    def classify(self, query: str, mode: str = "chat") -> RouteDecision:
        text = (query or "").strip()
        if not text:
            return RouteDecision(Intent.CLARIFICATION, 1.0, "empty_query")
        if mode == "travel_plan":
            return RouteDecision(Intent.TRAVEL_PLAN, 1.0, "explicit_mode")
        if self._chat.search(text):
            return RouteDecision(Intent.CHAT, 0.99, "greeting")
        matches = [
            intent for pattern, intent in (
                (self._bill_query, Intent.BILL_QUERY),
                (self._billing, Intent.BILLING),
                (self._city, Intent.CITY_OPERATION),
                (self._plan, Intent.TRAVEL_PLAN),
                (self._rag, Intent.TRAVEL_RAG),
            ) if pattern.search(text) or (
                intent is Intent.BILLING and self._expense_amount.search(text) and self._expense_write.search(text)
            )
        ]
        if len(matches) == 1 and not re.search(r"不要|不用|别|暂不|先不|无需|顺便|同时|以及|怎么记账", text):
            if matches[0] is Intent.BILLING and re.search(r"能否|可否|是否|怎么|如何|能算|可以算|吗[？?。！!]*$", text):
                return RouteDecision(Intent.SUPERVISOR, 0.45, "ambiguous_or_mixed")
            return RouteDecision(matches[0], 0.93, "single_intent_keyword")
        return RouteDecision(Intent.SUPERVISOR, 0.45, "ambiguous_or_mixed")
