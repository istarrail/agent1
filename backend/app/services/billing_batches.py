"""Parse fully specified batches before a model can merge equal amounts or book a subtotal."""
import re
from decimal import Decimal

from fastapi import HTTPException

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.operation.schemas.bills import BillItem
from app.core.constants import CITY_ADCODE_MAP
from app.services.billing_amounts import normalize_money
from app.services.billing_intents import CATEGORY_HINTS

_ITEM = "|".join(p.pattern for _, p in CATEGORY_HINTS)
_COUNT = r"\d{1,3}|[一二两三四五六七八九十]"
_PRICE = r"\d{1,8}(?:\.\d{1,2})?"
_START = re.compile(rf"^(?:(?P<count>{_COUNT})笔都)?(?:请)?(?:帮我|替我)?(?:记账|记上|登记|记下来)[:：，,]?")
_TOTAL = re.compile(rf"(?:总共|合计|总计|一共|共)({_PRICE})元")
_DETAIL = re.compile(
    rf"(?:在)?(?P<city>[\u4e00-\u9fff]{{2,12}}?)?(?:(?:{_ITEM}|交通)费?改成)?"
    rf"(?P<item>{_ITEM})(?:费)?(?:花了|用了|付了)?(?P<price>{_PRICE})元"
)
_REPEATED = re.compile(
    rf"(?:在)?(?P<city>[\u4e00-\u9fff]{{2,12}}?)(?:先后|一共)?"
    rf"(?:(?P<item>{_ITEM})(?:了)?(?P<n>{_COUNT})次|打了(?P<taxi>{_COUNT})次车)"
    rf"[，,]?(?:每次|每笔)(?:都)?(?:付了|花了|是)?(?P<price>{_PRICE})元"
    rf"(?:[，,]?分(?P<count>{_COUNT})笔)?(?P<end>记账|记上|登记)?"
)


def _count(value):
    return int(value) if value.isdecimal() else "零一二三四五六七八九十".index(value.replace("两", "二"))


def _item(name, price):
    category = next(k for k, pattern in CATEGORY_HINTS if pattern.fullmatch(name))
    return BillItem(amount=price, category=category)


def reject():
    return AgentResult(AgentStatus.CLARIFICATION, "记账未完成，请核对城市、逐笔金额、笔数和合计。",
                       code="billing_batch_mismatch")


def parse_batch(query: str) -> list[tuple[str, BillItem]] | AgentResult | None:
    if not re.search(r"记账|记上|登记|记下来", query):
        return None
    try:
        text = normalize_money(query.strip().rstrip("。！!"))
    except HTTPException:
        return None
    command = _START.match(text)
    body = text[command.end():] if command else text
    count = _count(command["count"]) if command and command["count"] else None
    if re.search(r"每次|每笔", body):
        match = _REPEATED.fullmatch(body)
        if not match or not (command or match["end"]) or match["city"] not in CITY_ADCODE_MAP:
            return reject()
        n = _count(match["n"] or match["taxi"])
        if (not 1 <= n <= 50 or not Decimal(match["price"]) or count not in (None, n)
                or match["count"] and _count(match["count"]) != n):
            return reject()
        return [(match["city"], _item(match["item"] or "打车", match["price"])) for _ in range(n)]

    if not command:
        return None
    parts = re.split("[，,、;；]", body)
    declared = re.fullmatch(rf"({_COUNT})笔(?:就行|即可)?", parts[-1])
    if declared:
        if count is not None and count != _count(declared[1]):
            return reject()
        count = _count(declared[1])
        parts.pop()
    summary = _TOTAL.fullmatch(parts[-1]) if parts else None
    if summary:
        parts.pop()
    elif re.search(r"(?:一共|总计|合计|总共|共)\d+(?:\.\d+)?元", body):
        return reject()
    # Other batches stay on the existing guarded model path.
    if not summary and count is None:
        prices = re.findall(r"(\d+(?:\.\d+)?)元", body)
        if len(set(map(Decimal, prices))) == len(prices):
            return None
    if not 1 <= len(parts) <= 50 or count not in (None, len(parts)):
        return reject()
    rows, city = [], None
    for part in parts:
        detail = _DETAIL.fullmatch(part)
        if not detail or not Decimal(detail["price"]):
            return reject()
        city = detail["city"] or city
        if city not in CITY_ADCODE_MAP:
            return reject()
        rows.append((city, _item(detail["item"], detail["price"])))
    if summary and sum(item.amount for _, item in rows) != Decimal(summary[1]):
        return reject()
    return rows
