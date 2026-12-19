from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.agent.contracts import AgentResult, AgentStatus, legacy_message
from app.agent.operation.schemas.bills import BillItem
from app.agent.policy import ToolPolicy
from app.core.constants import CITY_ADCODE_MAP
from app.models import Bill, BillSubmission, LightCity, Trip, User
from app.services.billing_intents import BillingPlan
from app.services.billing_memory import Addition, BillingMemory
from app.services.billing_validation import billing_cities as billing_cities
from app.services.billing_validation import mentioned_cities, validate_bills
from app.services.receipts import restore_result


class SmartBillingService:
    def __init__(
        self, session, user_id: int, request_id: str, query_hash: str, *, billing_ref: str | None = None
    ):
        self.session = session
        self.user_id = user_id
        self.request_id = request_id
        self.query_hash = query_hash
        self.pending: dict[str, list[BillItem]] = {}
        self.memory = BillingMemory(session, user_id, billing_ref)
        self.addition: Addition | None = None

    async def _receipt(self) -> BillSubmission | None:
        receipt = await self.session.get(BillSubmission, (self.user_id, self.request_id))
        if receipt and receipt.query_hash != self.query_hash:
            raise HTTPException(409, "此提交编号已用于另一条消息")
        return receipt

    @staticmethod
    def _result(receipt: BillSubmission) -> AgentResult:
        if receipt.outcome is None:
            return AgentResult(AgentStatus.SUCCESS, receipt.reply)
        return restore_result(receipt.outcome)

    async def replay_result(self) -> AgentResult | None:
        async with self.session.begin():
            receipt = await self._receipt()
            return self._result(receipt) if receipt else None

    async def replay(self) -> str | None:
        result = await self.replay_result()
        return legacy_message(result) if result else None

    def stage(self, city_name: str, bills: list[BillItem]) -> None:
        # Tool calls can run in parallel. Keep this request-local step free of
        # awaits and database access until the entire agent turn has finished.
        ToolPolicy.require_user(self.user_id)
        self.pending.setdefault(city_name, []).extend(bills)

    def _check_request(self, query: str) -> None:
        self.pending = validate_bills(query, self.pending)

    async def commit(
        self, *, query: str, plan: BillingPlan | None = None, guide: AgentResult | None = None
    ) -> str:
        ToolPolicy.require_user(self.user_id)
        if plan:
            if self.pending or query != plan.clause or bool(plan.guide) != bool(guide):
                raise HTTPException(400, "组合操作与请求不一致")
            self.stage(plan.city, [plan.bill])
        self._check_request(query)
        items = [item for bills in self.pending.values() for item in bills]
        cities = "、".join(sorted(self.pending))
        total = sum((item.amount for item in items), Decimal("0"))
        reply = f"在{cities}记账{len(items)}笔，共{total:.2f}元。"
        if len(reply) > 255:
            reply = f"在{len(self.pending)}个城市记账{len(items)}笔，共{total:.2f}元。"

        try:
            async with self.session.begin():
                # Serialize smart writes for this user on MySQL. The receipt PK
                # independently enforces uniqueness across processes.
                owner = await self.session.scalar(
                    select(User.id).where(User.id == self.user_id).with_for_update()
                )
                if owner is None:
                    raise HTTPException(404, "用户不存在")
                if receipt := await self._receipt():
                    return legacy_message(self._result(receipt))

                receipt = BillSubmission(
                    user_id=self.user_id,
                    request_id=self.request_id,
                    query_hash=self.query_hash,
                    reply=reply,
                )
                self.session.add(receipt)
                await self.session.flush()

                saved = {}
                for city, bills in self.pending.items():
                    if self.addition:
                        if plan or self.pending != {self.addition.city: [self.addition.item]}:
                            raise HTTPException(400, "追加消费与原行程不一致")
                        trip_id = await self.memory.lock_trip(self.addition)
                    else:
                        trip_id = (await self._latest_trip(CITY_ADCODE_MAP[city])).id
                    saved[city] = [
                        Bill(trip_id=trip_id, amount=bill.amount, category=bill.category) for bill in bills
                    ]
                    self.session.add_all(saved[city])
                await self.session.flush()
                result = AgentResult(AgentStatus.SUCCESS, reply)
                if plan:
                    # Mixed requests have exactly one billing trip, even when lighting another city.
                    if plan.light and plan.light != plan.city:
                        await self._latest_trip(CITY_ADCODE_MAP[plan.light])
                        await self.session.flush()
                    trip_total = None
                    if plan.total:
                        trip_total = await self.session.scalar(
                            select(func.sum(Bill.amount)).where(Bill.trip_id == trip_id)
                        )
                        if trip_total is None:
                            raise RuntimeError("Missing total after bill insert")
                    result = plan.outcome(reply, trip_total, guide)
                result.data = {**(result.data or {}), "billing_ref": self.request_id}
                receipt.outcome = {
                    **result.as_dict(),
                    "_memory": await self.memory.snapshot(saved, mentioned_cities(query)),
                }
            return legacy_message(result)
        except IntegrityError:
            # If another transaction committed this very submission, replay it.
            # Other constraint violations still fail the entire batch.
            if reply := await self.replay():
                return reply
            raise

    async def _latest_trip(self, adcode: str) -> Trip:
        lit = await self.session.scalar(
            select(LightCity.id).where(
                LightCity.user_id == self.user_id,
                LightCity.adcode == adcode,
            )
        )
        if lit is None:
            self.session.add(LightCity(user_id=self.user_id, adcode=adcode))
        trip = await self.session.scalar(
            select(Trip)
            .where(
                Trip.user_id == self.user_id,
                Trip.adcode == adcode,
            )
            .order_by(Trip.create_time.desc(), Trip.id.desc())
            .limit(1)
            .with_for_update()
        )
        if trip is None:
            trip = Trip(user_id=self.user_id, adcode=adcode)
            self.session.add(trip)
            await self.session.flush()
        return trip
