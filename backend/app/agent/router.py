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
    _bill_query = re.compile(
        r"^(?:帮我|请)?(?:查(?:看|一下)?|看看|列出)[^，。！？；\n]{0,20}(?:账单|消费记录|消费明细)[。？！!?]*$"
        r"|(?:上次|这次|这趟|之前|旅行里|旅行中).{0,20}(?:花了|花费|住宿费|餐饮费|交通费).{0,6}多少(?:钱|元)?[?？。]*$"
    )
    _billing = re.compile(r"^(?:请|帮我|请帮我)?(?:记一笔|记账[:：，, ]).+")
    _expense_amount = re.compile(r"\d+(?:\.\d{1,2})?\s*(?:块(?:钱)?|元)")
    _expense_statement = re.compile(
        r"[\u4e00-\u9fff ]{0,16}(?:早餐|午餐|晚餐|早饭|午饭|晚饭|吃饭|打车|地铁|住宿|门票)"
        r"(?:花了|用了|付了)\s*" + _expense_amount.pattern + r"[。！!]*"
    )
    _non_write = re.compile(r"如果|假如|假设|预算|计划|预计|比如|没有|查|问|不要|不用|别|暂不|先不|无需|怎么|如何|吗|[？?]")
    _possible_write = re.compile(r"记账|记一笔|帮我登记|帮我记|这笔|花了|付了|支付了|消费了")
    _expense_write = re.compile(
        r"(?:算到|计入|记到|记入|登记到)(?:[^，。！？；\n]{0,16})(?:开销|支出|消费|账单|旅行)"
        r"|(?:帮我|请|麻烦)把?[^，。！？；\n]{0,12}(?:记账|记一笔|记下|入账)"
    )
    _city = re.compile(r"^(?:请|帮我|请帮我)?点亮[\u4e00-\u9fff、， ]{1,28}$")
    _rag = re.compile(r"(?:有什么|有哪些|介绍一下|推荐).{0,14}(?:景点|美食)|(?:开放时间|实时余票|天气).*[？?]$"
                      r"|(?:景点|景区|博物馆).{0,24}(?:租用|租借|寄存|服务台|入口|出口).{0,16}(?:哪|何处|怎么)")
    _chat = re.compile(
        r"^(?:你好|您好|嗨|hello|hi|谢谢(?:你(?:的帮助)?)?|再见|"
        r"(?:早上好|早安|中午好|午安|下午好|晚上好|晚安)(?:[，,！! ]+(?:祝|愿|今天过得)[^，。！？]{1,14})?)"
        r"[！!。,.？? ]*$", re.I,
    )
    _conversation = re.compile(
        r"(?:随便聊|陪我聊|聊聊天|聊两句|说说话|唠会儿?嗑|聊聊.{1,8}|"
        r"(?:讲|听|说).{0,12}(?:笑话|故事|段子))(?:吧|吗|呀|呢|啊)?[。？！!?]*$"
    )
    _domain = re.compile(r"旅行|旅游|行程|攻略|规划|预算|路线|景点|美食|天数|住宿|交通|酒店|车票|预订|预约|"
                         r"账|消费|花了|点亮|去过|记录|登记|支出|费用|金额|元|块钱|出发|目的地|天气")

    @classmethod
    def needs_bill_receipt(cls, query: str, intent: Intent) -> bool:
        # Ambiguous expense requests still need proof of a write, even when
        # the supervisor selected a different child or got a generic reply.
        return intent is Intent.BILLING or bool(
            intent is Intent.SUPERVISOR and cls._expense_amount.search(query)
            and cls._possible_write.search(query) and not cls._non_write.search(query)
        )

    def classify(self, query: str, mode: str = "chat") -> RouteDecision:
        text = (query or "").strip()
        if not text:
            return RouteDecision(Intent.CLARIFICATION, 1.0, "empty_query")
        if mode == "travel_plan":
            return RouteDecision(Intent.TRAVEL_PLAN, 1.0, "explicit_mode")
        if (self._chat.search(text) or self._conversation.search(text)) and not self._domain.search(text):
            return RouteDecision(Intent.CHAT, 0.99, "greeting")
        matches = [
            intent for pattern, intent in (
                (self._bill_query, Intent.BILL_QUERY),
                (self._billing, Intent.BILLING),
                (self._city, Intent.CITY_OPERATION),
                (self._plan, Intent.TRAVEL_PLAN),
                (self._rag, Intent.TRAVEL_RAG),
            ) if pattern.search(text) or (
                intent is Intent.BILLING and (
                    (self._expense_amount.search(text) and self._expense_write.search(text))
                    or (self._expense_statement.fullmatch(text) and not self._non_write.search(text))
                )
            )
        ]
        if len(matches) == 1 and not re.search(r"不要|不用|别|暂不|先不|无需|顺便|同时|以及|怎么记账", text):
            if matches[0] is Intent.BILLING and re.search(r"能否|可否|是否|怎么|如何|能算|可以算|吗[？?。！!]*$", text):
                return RouteDecision(Intent.SUPERVISOR, 0.45, "ambiguous_or_mixed")
            return RouteDecision(matches[0], 0.93, "single_intent_keyword")
        return RouteDecision(Intent.SUPERVISOR, 0.45, "ambiguous_or_mixed")
