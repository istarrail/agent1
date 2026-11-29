"""Create/delete one isolated live-test user. Never reads unrelated rows."""
import argparse
import asyncio
import json
import secrets
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import delete, select

from app.config.db_config import async_engine, async_session_factory
from app.models import Bill, Budget, LightCity, Note, Plan, Trip, User


async def create():
    suffix = secrets.token_hex(6)
    email = f"web-live-{suffix}@example.com"
    password = secrets.token_urlsafe(12)[:16]
    async with async_session_factory() as session:
        async with session.begin():
            user = User(email=email, username="Web联调测试", password=password)
            session.add(user)
            await session.flush()
            user_id = user.id
    print(json.dumps({"user_id": user_id, "email": email, "password": password}, ensure_ascii=False))


async def cleanup(user_id: int):
    async with async_session_factory() as session:
        async with session.begin():
            user = await session.scalar(select(User).where(User.id == user_id))
            if not user:
                print(json.dumps({"cleaned": False, "reason": "not_found"}))
                return
            if user.username != "Web联调测试" or not (user.email.startswith("web-live-") and user.email.endswith("@example.com")):
                raise ValueError("Refusing to delete a user outside the isolated live-test fixtures")
            trips = list((await session.scalars(select(Trip.id).where(Trip.user_id == user_id))).all())
            if trips:
                await session.execute(delete(Bill).where(Bill.trip_id.in_(trips)))
                await session.execute(delete(Note).where(Note.trip_id.in_(trips)))
            for model in (Budget, Plan, LightCity, Trip):
                await session.execute(delete(model).where(model.user_id == user_id))
            await session.execute(delete(User).where(User.id == user_id))
    print(json.dumps({"cleaned": True, "user_id": user_id}))


async def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create")
    clean = sub.add_parser("cleanup")
    clean.add_argument("--user-id", type=int, required=True)
    args = parser.parse_args()
    if args.command == "create":
        await create()
    else:
        await cleanup(args.user_id)
    await async_engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
