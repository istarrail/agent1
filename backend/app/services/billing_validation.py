"""Compare proposed bills to the user's explicit amounts, cities and categories."""

import re
from collections import Counter
from decimal import Decimal

from fastapi import HTTPException

from app.agent.contracts import AgentResult
from app.agent.operation.schemas.bills import BillItem
from app.core.constants import CITY_ADCODE_MAP
from app.services.billing_amounts import normalize_money
from app.services.billing_batches import parse_batch
from app.services.billing_intents import CATEGORY_HINTS

_CITY = re.compile("|".join(map(re.escape, sorted(CITY_ADCODE_MAP, key=len, reverse=True))))


_AMOUNT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:元|块)")
_INVALID_AMOUNT = re.compile(r"(?<!\d)[-−－负]\s*[¥￥]?\s*\d|\d+\.\d{3,}\s*(?:元|块)")
_READ_ONLY = re.compile(
    r"不要|不用|别记|暂不|先不|无需|不记账|不需要|假如|如果|假设|是否|能否|可否|怎么|如何|贵不贵|[?？]|吗[。！! ]*$"
    r"|(?:查看|查询|查一下|看看).{0,15}(?:账单|消费|支出)|先问|先确认|先核对|别入账|别操作|不要执行|举例"
)


def billing_cities(query: str) -> set[str]:
    return set(_CITY.findall(query))


def mentioned_cities(query: str) -> list[str]:
    return _CITY.findall(query)


def validate_bills(query: str, proposed: dict[str, list[BillItem]]) -> dict[str, list[BillItem]]:
    if not proposed or any(not bills for bills in proposed.values()):
        raise HTTPException(400, "请提供消费明细")
    if sum(map(len, proposed.values())) > 50:
        raise HTTPException(400, "一条消息最多记录50笔消费，请分开发送")
    if any(not CITY_ADCODE_MAP.get(city) for city in proposed):
        raise HTTPException(400, "请选择支持记账的城市")
    # A failed validation must not change the candidate objects supplied by a tool.
    pending = {city: [item.model_copy() for item in bills] for city, bills in proposed.items()}
    batch = parse_batch(query)
    if isinstance(batch, AgentResult):
        raise HTTPException(400, batch.message)
    if batch:
        expected = Counter((city, bill.amount, bill.category) for city, bill in batch)
        actual = Counter(
            (city, bill.amount, bill.category) for city, bills in pending.items() for bill in bills
        )
        if actual != expected:
            raise HTTPException(400, "消费明细与原文不一致")
        return pending
    query = normalize_money(query)
    if _READ_ONLY.search(query):
        raise HTTPException(400, "未写入消费。如需记账，请明确说明城市、消费项目和金额")
    if _INVALID_AMOUNT.search(query):
        raise HTTPException(400, "金额必须为正数，最多保留两位小数")
    items = [bill for bills in pending.values() for bill in bills]
    amounts = [Decimal(value) for value in _AMOUNT.findall(query)]
    if not amounts or Counter(amounts) != Counter(bill.amount for bill in items):
        raise HTTPException(400, "金额或笔数与原文不一致，请逐笔标明金额和单位")
    cities = billing_cities(query)
    if not cities:
        raise HTTPException(400, "请明确这笔消费所在的城市")
    if len(cities) == 1 and set(pending) != cities:
        raise HTTPException(400, "消费城市与原文不一致，请核对城市")
    # Only override the model when one unambiguous item matches the amount.
    for part in re.split(r"[,，、;；。\n]", query):
        values = _AMOUNT.findall(part)
        if len(values) != 1:
            continue
        matching = [item for item in items if item.amount == Decimal(values[0])]
        hints = [category for category, pattern in CATEGORY_HINTS if pattern.search(part)]
        if len(matching) == len(hints) == 1:
            matching[0].category = hints[0]
    if len(cities) < 2:
        return pending

    # A small model may fold multiple cities into one call. Only correct
    # the grouping if each explicit amount uniquely identifies a bill.
    mismatch = HTTPException(400, "无法确认每笔消费的城市，请按城市分别列明金额")
    pairs = []
    for part in re.split(r"[,，、;；。\n]", query):
        names, amounts = _CITY.findall(part), _AMOUNT.findall(part)
        if not names and not amounts:
            continue
        if len(names) != 1 or len(amounts) != 1:
            raise mismatch
        pairs.append((names[0], Decimal(amounts[0])))
    actual = [(city, bill.amount) for city, bills in pending.items() for bill in bills]
    if Counter(pairs) == Counter(actual):
        return pending
    by_amount = {bill.amount: bill for bills in pending.values() for bill in bills}
    if (
        len(by_amount) != len(actual)
        or not pending.keys() <= cities
        or Counter(amount for _, amount in pairs) != Counter(amount for _, amount in actual)
    ):
        raise mismatch
    corrected = {}
    for city, amount in pairs:
        corrected.setdefault(city, []).append(by_amount[amount])
    return corrected
