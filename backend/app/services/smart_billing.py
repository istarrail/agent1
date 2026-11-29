from asyncio import Lock
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.constants import CITY_ADCODE_MAP
from app.models import Bill, BillSubmission, LightCity, Trip, User
from app.agent.policy import ToolPolicy


class SmartBillingService:
    def __init__(self, session, user_id: int, request_id: str, query_hash: str):
        self.session = session
        self.user_id = user_id
        self.request_id = request_id
        self.query_hash = query_hash
        self.lock = Lock()

    async def _receipt(self) -> BillSubmission | None:
        receipt = await self.session.get(BillSubmission, (self.user_id, self.request_id))
        if receipt and receipt.query_hash != self.query_hash:
            raise HTTPException(409, "此提交编号已用于另一条消息")
        return receipt

    async def replay(self) -> str | None:
        async with self.session.begin():
            receipt = await self._receipt()
            return receipt.reply if receipt else None

    async def record(self, city_name: str, bills) -> str:
        ToolPolicy.require_user(self.user_id)
        # A model can submit multiple tool calls against the same session.
        async with self.lock:
            return await self._record(city_name, bills)

    async def _record(self, city_name: str, bills) -> str:
        adcode = CITY_ADCODE_MAP.get(city_name)
        if not adcode:
            raise HTTPException(400, "请选择支持记账的城市")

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
                    return receipt.reply

                reply = f"在{city_name}记账{len(bills)}笔，共{sum((bill.amount for bill in bills), Decimal('0')):.2f}元。"
                self.session.add(BillSubmission(
                    user_id=self.user_id, request_id=self.request_id, query_hash=self.query_hash, reply=reply,
                ))
                await self.session.flush()

                lit = await self.session.scalar(select(LightCity.id).where(
                    LightCity.user_id == self.user_id, LightCity.adcode == adcode,
                ))
                if lit is None:
                    self.session.add(LightCity(user_id=self.user_id, adcode=adcode))

                trip = await self.session.scalar(select(Trip).where(
                    Trip.user_id == self.user_id, Trip.adcode == adcode,
                ).order_by(Trip.create_time.desc(), Trip.id.desc()).limit(1).with_for_update())
                if trip is None:
                    trip = Trip(user_id=self.user_id, adcode=adcode)
                    self.session.add(trip)
                    await self.session.flush()

                self.session.add_all([
                    Bill(trip_id=trip.id, amount=bill.amount, category=bill.category)
                    for bill in bills
                ])
                await self.session.flush()
                return reply
        except IntegrityError:
            # If another transaction committed this very submission, replay it.
            # Other constraint violations still fail the entire batch.
            if reply := await self.replay():
                return reply
            raise
