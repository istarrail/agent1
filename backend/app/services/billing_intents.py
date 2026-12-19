"""Parse only fully specified bill commands with independently verifiable follow-ups."""
import re
from dataclasses import dataclass
from decimal import Decimal

from pydantic import ValidationError

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.operation.schemas.bills import BillItem
from app.core.constants import CATEGORY_ENUM_MAP, CITY_ADCODE_MAP


def requested_categories(query: str) -> set[int]:
    return {key for key, name in CATEGORY_ENUM_MAP.items() if name in query and
            (key != 6 or re.search(r"其他(?:类|费用|消费|开销|支出)", query))}


CATEGORY_HINTS = (
    (1, re.compile(r"打车|出租车|网约车|地铁|公交|轮渡|火车票|机票")),
    (2, re.compile(r"早餐|午餐|晚餐|早饭|午饭|晚饭|餐饮|咖啡|奶茶")),
    (3, re.compile(r"购物|买礼物|买纪念品|买伴手礼")),
    (4, re.compile(r"住宿费|房费")),
    (5, re.compile(r"景区门票|电影票")),
)
_WRITE = r"记账|记一笔|记一下|记下|记上|入账|登账|登记"
_FOLLOW = re.compile(r"顺便|同时|然后|推荐|规划|安排|点亮|告诉我|查询|查一下|总共|合计|总计|"
                     r"(?:别|不要|不用|先不|暂不)记")
_ITEM = "|".join(pattern.pattern for _, pattern in CATEGORY_HINTS)
_EXPENSE = re.compile(
    rf"(?:请|麻烦)?(?:帮我)?(?:把)?(?:(?P<before>{_WRITE})[:：]?)?"
    rf"(?:在)?(?P<city>[\u4e00-\u9fff]{{2,12}}?)(?:市)?(?:那笔|这笔)?(?:吃|坐|喝)?"
    rf"(?P<item>{_ITEM})(?:费|票)?(?:花了|用了|付了|是)?(?P<amount>\d{{1,8}}(?:\.\d{{1,2}})?)(?:元|块钱?)"
    rf"(?:[，,]?(?:请|麻烦)?(?:帮我)?(?P<after>{_WRITE}))?"
)
_CONNECTOR = re.compile(r"^(?:顺便|同时|然后|再|并且|并)?(?:请)?(?:帮我)?")
_TOTAL = re.compile(r"(?:告诉我|查一下|查询|看看|算一下)?(?:这趟|本次|这次)(?:旅行|行程)?"
                    r"(?:一共|总共|合计|总计|累计)?(?:花了多少(?:钱|元)?|花费|消费总额|总支出|总额)")
_LIGHT = re.compile(r"点亮(?P<first>[\u4e00-\u9fff]+)|(?:把)?(?P<last>[\u4e00-\u9fff]+?)(?:也)?点亮")
_GUIDE = re.compile(r"推荐(?:一下|一项|一个|一处)?(?P<city>[\u4e00-\u9fff]+?)(?:的)?"
                    r"(?P<topic>早茶美食|早茶|美食|小吃|游玩去处|游玩景点|景点)")
_SKIP = re.compile(r"(?:先|暂时)?(?:别|不要|不用|不)记(?:账)?$")


@dataclass
class BillingPlan:
    clause: str
    city: str
    bill: BillItem
    excluded: tuple[str, Decimal] | None = None
    light: str | None = None
    total: bool = False
    guide: tuple[str, str] | None = None

    def outcome(self, reply: str, total: Decimal | None, guide: AgentResult | None) -> AgentResult:
        actions = [{"action": "add_bill", "city": self.city, "status": "success",
                    "amount": f"{self.bill.amount:.2f}", "category": self.bill.category}]
        effects = actions.copy()
        messages = [reply]
        if self.excluded:
            city, amount = self.excluded
            actions.append({"action": "exclude_bill", "city": city, "amount": f"{amount:.2f}", "status": "success"})
            messages.append(f"{city}的{amount:.2f}元未记入。")
        if self.light:
            actions.append({"action": "light_city", "city": self.light, "status": "success"})
            effects.append(actions[-1])
            messages.append(f"{self.light}已点亮。")
        if total is not None:
            actions.append({"action": "trip_total", "city": self.city, "amount": f"{total:.2f}", "status": "success"})
            messages.append(f"{self.city}本次行程合计{total:.2f}元。")
        if guide:
            actions.append({"action": "guide", "city": self.guide[0], "status": guide.status.value, "code": guide.code})
            messages.append(guide.message)
        partial = guide is not None and not guide.ok
        return AgentResult(
            AgentStatus.PARTIAL if partial else AgentStatus.SUCCESS, "\n".join(messages),
            data={"actions": actions}, side_effects=effects, citations=guide.citations if guide else [],
            code="guide_incomplete" if partial else None,
        )


def _parse(query: str) -> BillingPlan | None:
    text = re.sub(r"[ \t]", "", query).rstrip("。！!")
    parts = re.split(r"[，,；;。\n]", text)
    if len(parts) > 1 and re.fullmatch(rf"(?:请|麻烦)?(?:帮我)?(?:{_WRITE})", parts[1]):
        parts[:2] = [parts[0] + "，" + parts[1]]
    if len(parts) < 2 or len(parts) > 5:
        return None
    match = _EXPENSE.fullmatch(parts[0])
    if not match or not (match["before"] or match["after"]) or match["city"] not in CITY_ADCODE_MAP:
        return None
    category = next(key for key, pattern in CATEGORY_HINTS if pattern.fullmatch(match["item"]))
    try:
        bill = BillItem(amount=match["amount"], category=category)
    except ValidationError:
        return None
    plan = BillingPlan(parts[0], match["city"], bill)
    for raw in parts[1:]:
        part = _CONNECTOR.sub("", raw).rstrip("？?")
        if _TOTAL.fullmatch(part) and not plan.total:
            plan.total = True
        elif raw.endswith(("？", "?")):
            return None
        elif (light := _LIGHT.fullmatch(part)) and not plan.light:
            city = light["first"] or light["last"]
            if city not in CITY_ADCODE_MAP:
                return None
            plan.light = city
        elif (guide := _GUIDE.fullmatch(part)) and not plan.guide:
            if guide["city"] not in CITY_ADCODE_MAP:
                return None
            plan.guide = (guide["city"], guide["topic"])
        elif (skip := _SKIP.search(part)) and not plan.excluded:
            excluded = _EXPENSE.fullmatch(part[:skip.start()])
            if (not excluded or excluded["before"] or excluded["after"]
                    or excluded["city"] not in CITY_ADCODE_MAP):
                return None
            plan.excluded = (excluded["city"], Decimal(excluded["amount"]))
            if plan.excluded == (plan.city, bill.amount):
                return None
        else:
            return None
    return plan


def explicit_items(query: str, city: str) -> list[BillItem] | None:
    """Only accept a complete, single-city list with one known category per price."""
    command = re.fullmatch(
        rf"(?:请)?(?:帮我|替我)?(?:把|记账[:：]?|登记[:：]?)?{re.escape(city)}"
        rf"(?P<items>.+?)(?:都|一起)?(?:记了|记上|记下来|登记|记账)[。！!]?", query,
    )
    if not command:
        return None
    parts = re.split(r"[和、，,；;]", command["items"])
    if not 2 <= len(parts) <= 50:
        return None
    bills = []
    for part in parts:
        item = re.fullmatch(rf"({_ITEM})(?:费)?(\d{{1,8}}(?:\.\d{{1,2}})?)元", part)
        if not item or Decimal(item[2]) <= 0:
            return None
        category = next(key for key, pattern in CATEGORY_HINTS if pattern.fullmatch(item[1]))
        bills.append(BillItem(amount=item[2], category=category))
    return bills


def decompose(query: str) -> BillingPlan | AgentResult | None:
    if not re.search(_WRITE, query) or not _FOLLOW.search(query):
        return None
    if re.match(r"^\s*(?:请|麻烦)?(?:先|暂时)?(?:不要|别|不用|不)记账", query):
        return AgentResult(AgentStatus.CLARIFICATION, "记账未完成，已按要求跳过，未写入消费。",
                           code="billing_rejected")
    return _parse(query) or AgentResult(
        AgentStatus.CLARIFICATION, "尚未记账。请分别说明要记的消费和其他要求，推荐请写明城市。",
        code="billing_mixed_request",
    )
