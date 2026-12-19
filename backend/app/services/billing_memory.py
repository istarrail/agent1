"""Resolve references only against committed submissions in the active conversation."""
import re
from dataclasses import dataclass
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.operation.schemas.bills import BillItem
from app.core.constants import CATEGORY_ENUM_MAP, CITY_ADCODE_MAP
from app.models import Bill, BillSubmission, Trip
from app.services.billing_amounts import normalize_money
from app.services.billing_intents import CATEGORY_HINTS, requested_categories


_REFERENCE = re.compile(
    r"(?:刚才|上面|之前|上一笔|上笔|前一笔|刚刚|前面|上次|方才|刚记|那笔|这笔|"
    r"这趟|那趟|这个城市|那个城市|同一座?城市|同一个城市|第[一二三四五六七八九十\d]+个城市)"
)
_ORDINAL = re.compile(r"第([一二三四五六七八九十\d]+)个城市")
_SINGLE = re.compile(r"上一笔|上笔|前一笔|那笔|这笔|刚(?:才|刚)?记的")
_READ = re.compile(r"多少|几块|几元|查一下|查看|看看|查询|统计|明细|总计|合计|总额|哪[个座]城市|什么类|哪一类|是什么")
_TRIP = re.compile(r"趟|旅行|行程|城市|一共|总共|总计|合计|累计|总额")
_ADD = re.compile(r"再(?:给我)?(?:记|加|算|添)|追加|补记|记账|记一笔|记上|记下")
_ITEM = "|".join(pattern.pattern for _, pattern in CATEGORY_HINTS)
_EXPENSE = re.compile(
    r"(?:还是|在|给|往|算在)?(?:刚才|刚刚|上面|前面|上一笔|上笔|之前)?(?:的)?"
    r"(?:那趟|这趟|这个城市|那个城市|同一个城市|同一座城市|第[一二三四五六七八九十\d]+个城市)"
    r"(?:旅行|行程)?[，,]?(?:请|帮我)?(?:再)?(?:记|加|添|补记|追加)(?:一笔|上|个账|账)?[，,：:]?"
    rf"(?:喝|吃|坐)?(?P<item>{_ITEM})(?:车费|费|票)?(?:花了|用了|是|付了)?"
    r"(?P<amount>\d{1,8}(?:\.\d{1,2})?)元(?:[，,]?(?:请|帮我)?记账)?[。！!]*"
)


def unclear() -> AgentResult:
    return AgentResult(AgentStatus.CLARIFICATION, "无法确定你指的是哪笔消费或哪次行程。请写明城市和消费项目。",
                       code="billing_reference_unclear")


@dataclass(frozen=True)
class Addition:
    city: str
    trip_id: int
    anchor_id: int
    item: BillItem


class BillingMemory:
    def __init__(self, session, user_id: int, reference: str | None):
        self.session = session
        self.user_id = user_id
        self.reference = reference

    async def _load(self) -> dict:
        if not self.reference:
            return {}
        receipt = await self.session.get(BillSubmission, (self.user_id, self.reference))
        return (receipt.outcome or {}).get("_memory", {}) if receipt else {}

    async def snapshot(self, saved: dict[str, list[Bill]], order: list[str]) -> dict:
        # One anchor per distinct city, ordered by first mention, not model tool order.
        previous = await self._load()
        anchors = {row["city"]: row for row in previous.get("cities", [])}
        for city in dict.fromkeys(order):
            if city in saved:
                bills = saved[city]
                anchors[city] = {"city": city, "trip": bills[0].trip_id,
                                 "bill": bills[0].id, "single": len(bills) == 1}
        return {"cities": list(anchors.values()), "last": next(iter(saved)) if len(saved) == 1 else None}

    def _anchor(self, row):
        return select(Bill).join(Trip, Trip.id == Bill.trip_id).where(
            Trip.user_id == self.user_id, Trip.id == row["trip"], Bill.id == row["bill"],
            Trip.adcode == CITY_ADCODE_MAP[row["city"]],
        )

    async def lock_trip(self, addition: Addition) -> int:
        anchor = {"city": addition.city, "trip": addition.trip_id, "bill": addition.anchor_id}
        if await self.session.scalar(self._anchor(anchor).with_for_update()) is None:
            raise HTTPException(400, "原行程或账单已变更，请重新确认城市")
        return addition.trip_id

    async def resolve(self, query: str) -> AgentResult | Addition | None:
        if not _REFERENCE.search(query) or not (_SINGLE.search(query) or _TRIP.search(query)):
            return None
        adding = _ADD.search(query) and re.search(r"元|块|￥|¥", query)
        if not adding and not _READ.search(query) and not _SINGLE.search(query):
            return None
        if not self.reference or re.search(r"修改|改成|改为|撤销|删除|退款|取消|先别|不要|别记|不用|重新记", query):
            return unclear()
        async with self.session.begin():
            memory = await self._load()
            cities = memory.get("cities", [])
            ordinals = _ORDINAL.findall(query)
            if len(ordinals) > 1:
                return unclear()
            if ordinals:
                ordinal = ordinals[0]
                index = int(ordinal) if ordinal.isdecimal() else (
                    "一二三四五六七八九十".find(ordinal) + 1 if len(ordinal) == 1 else 0
                )
                row = cities[index - 1] if 1 <= index <= len(cities) else None
            else:
                row = next((c for c in cities if c["city"] == memory.get("last")), None)
            if not row or not (bill := await self.session.scalar(self._anchor(row))):
                return unclear()
            city = row["city"]
            if adding:
                try:
                    normalized = normalize_money(query)
                except HTTPException:
                    return unclear()
                match = _EXPENSE.fullmatch(re.sub(r"\s+", "", normalized))
                if not match or Decimal(match["amount"]) <= 0:
                    return unclear()
                category = next(k for k, pattern in CATEGORY_HINTS if pattern.fullmatch(match["item"]))
                return Addition(city, row["trip"], row["bill"], BillItem(amount=match["amount"], category=category))
            if _SINGLE.search(query) and not re.search(r"这趟|那趟|旅行|行程|总计|合计|总共|累计", query):
                if not row["single"] or not _READ.search(query):
                    return unclear()
                category = bill.custom_category or CATEGORY_ENUM_MAP.get(bill.category, "其他")
                return AgentResult(AgentStatus.SUCCESS, f"上一笔是{city}的{category}消费，{bill.amount:.2f}元。",
                                   data={"city": city, "amount": f"{bill.amount:.2f}", "source": "bill"})
            if not _TRIP.search(query):
                return unclear()
            categories = requested_categories(query)
            if categories:
                sums = dict((await self.session.execute(
                    select(Bill.category, func.sum(Bill.amount)).where(
                        Bill.trip_id == row["trip"], Bill.category.in_(categories),
                    ).group_by(Bill.category)
                )).all())
                values = {CATEGORY_ENUM_MAP[k]: sums.get(k, Decimal("0")) for k in sorted(categories)}
                total = sum(values.values())
                details = "，".join(f"{label} {amount:.2f}元" for label, amount in values.items())
                return AgentResult(AgentStatus.SUCCESS, f"{city}这趟旅行{details}，合计 {total:.2f}元。",
                                   data={"city": city, "total": f"{total:.2f}", "source": "trip_category"})
            total = await self.session.scalar(select(func.sum(Bill.amount)).where(Bill.trip_id == row["trip"]))
            if total is None:
                return unclear()
            return AgentResult(AgentStatus.SUCCESS, f"{city}这趟旅行合计 {total:.2f}元。",
                               data={"city": city, "total": f"{total:.2f}", "source": "trip_total"})
