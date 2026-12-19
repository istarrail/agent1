"""Local Qwen + MySQL billing checks. Run from backend with python -m evaluation.billing_live."""
import argparse
import asyncio
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from unittest.mock import patch
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx
import pymysql
from dotenv import load_dotenv
from sqlalchemy import select, text

from evaluation.api_ablation import parse_events
from evaluation.execute import BASE, ModelServer, fingerprint

HANGZHOU = "330100"
BEIJING = "110000"
LUNCH = (HANGZHOU, "80.00", 2)
CASES = [
    ("shortcut", "杭州今天午餐花了80元", [LUNCH]),
    ("supervisor", "昨晚杭州餐费86元，帮我登记。", [(HANGZHOU, "86.00", 2)]),
    ("metro", "今天在北京坐地铁用了12块，算到交通开销里。", [(BEIJING, "12.00", 1)]),
    ("same_city", "记账：杭州餐饮20.10元、打车35.50元", [(HANGZHOU, "20.10", 2), (HANGZHOU, "35.50", 1)]),
    ("cross_city", "记账：杭州午餐20元，北京打车35元", [(HANGZHOU, "20.00", 2), (BEIJING, "35.00", 1)]),
    ("question", "杭州午餐花了80元，贵吗？", []),
    ("negation", "不要记账，杭州午餐花了80元。", []),
]


@contextmanager
def temporary_database():
    load_dotenv(BASE / ".env")
    host = os.environ.get("DB_HOST", "localhost")
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("Only local MySQL instances are supported")
    name = "tracord_eval_" + uuid4().hex
    with pymysql.connect(host=host, port=int(os.getenv("DB_PORT", "3306")),
                         user=os.getenv("DB_USER", "root"), password=os.environ["DB_PASSWORD"],
                         autocommit=True, connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
        try:
            with patch.dict(os.environ, DB_NAME=name, JWT_SECRET_KEY=secrets.token_hex(32)):
                subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BASE, check=True)
                yield name
        finally:
            cur.execute(f"DROP DATABASE `{name}`")
            print("Temporary database removed", flush=True)


async def new_user():
    from app.config.db_config import async_session_factory
    from app.models import User
    async with async_session_factory.begin() as session:
        user = User(username="billing-eval", email=f"{uuid4().hex}@example.invalid",
                    password="", _password="evaluation-only")
        session.add(user)
        await session.flush()
        return user.id


async def snapshot(uid):
    from app.config.db_config import async_session_factory
    from app.models import Bill, BillSubmission, Trip, LightCity
    async with async_session_factory() as db:
        rows = await db.execute(select(Trip.adcode, Bill.amount, Bill.category)
                                .join(Trip, Trip.id == Bill.trip_id).where(Trip.user_id == uid))
        data = {"bills": sorted((code, str(amount), category) for code, amount, category in rows)}
        for key, table, col in (("trips", Trip, Trip.adcode), ("cities", LightCity, LightCity.adcode),
                                ("receipts", BillSubmission, BillSubmission.reply)):
            data[key] = sorted(await db.scalars(select(col).where(table.user_id == uid)))
        return data


def matches(data, expected, receipts):
    cities = sorted({row[0] for row in expected})
    return (data["bills"] == sorted(expected) and data["trips"] == data["cities"] == cities
            and len(data["receipts"]) == receipts)


async def database_race(shared, workers=12, *, mixed=False):
    from app.agent.operation.schemas.bills import BillItem
    from app.services.billing_intents import decompose
    from app.config.db_config import async_session_factory
    from app.services.smart_billing import SmartBillingService

    uid = await new_user()
    request = str(uuid4())
    barrier = asyncio.Barrier(workers)
    connections = set()

    async def submit():
        async with async_session_factory() as session:
            # Hold a distinct pooled connection per submitter until all are ready.
            async with session.begin():
                connections.add(await session.scalar(text("SELECT CONNECTION_ID()")))
                await asyncio.wait_for(barrier.wait(), 10)
            billing = SmartBillingService(session, uid, request if shared else str(uuid4()), "a" * 64)
            if mixed:
                plan = decompose("记账：杭州午餐20元，顺便点亮北京，告诉我这次总共花了多少")
                message = await billing.commit(query=plan.clause, plan=plan)
                result = await billing.replay_result()
                assert result.message == message and result.ok
                assert [a["action"] for a in result.data["actions"]] == ["add_bill", "light_city", "trip_total"]
                return result.data["actions"][-1]["amount"]
            billing.stage("杭州", [BillItem(amount=Decimal("20.00"), category=2)])
            billing.stage("北京", [BillItem(amount=Decimal("35.00"), category=1)])
            return await billing.commit(query=CASES[4][1])

    results = await asyncio.gather(*(submit() for _ in range(workers)), return_exceptions=True)
    expected = CASES[4][2] * (1 if shared else workers)
    data = await snapshot(uid)
    errors = [type(r).__name__ for r in results if isinstance(r, Exception)]
    if mixed:
        count = 1 if shared else workers
        totals = sorted(r for r in results if isinstance(r, str))
        expected_totals = ["20.00"] * workers if shared else sorted(f"{20*i}.00" for i in range(1, workers + 1))
        return {"id": "mixed_shared" if shared else "mixed_distinct", "workers": workers,
                "connections": len(connections), "errors": errors, "data": data, "totals": totals,
                "ok": len(connections) == workers and not errors and totals == expected_totals
                and data["cities"] == data["trips"] == sorted([HANGZHOU, BEIJING])
                and data["bills"] == [(HANGZHOU, "20.00", 2)] * count and len(data["receipts"]) == count}
    return {"id": "db_shared" if shared else "db_distinct", "workers": workers,
            "connections": len(connections), "errors": errors, "data": data,
            "ok": len(connections) == workers and not errors and all(r in data["receipts"] for r in results)
            and matches(data, expected, 1 if shared else workers)}


async def rollback_case():
    from sqlalchemy.exc import IntegrityError, OperationalError
    from app.agent.operation.schemas.bills import BillItem
    from app.config.db_config import async_session_factory
    from app.services.smart_billing import SmartBillingService

    uid = await new_user()
    async with async_session_factory.begin() as session:
        await session.execute(text("ALTER TABLE bills ADD CONSTRAINT eval_reject_second CHECK (amount <> 35.79)"))
    billing = SmartBillingService(async_session_factory(), uid, str(uuid4()), "a" * 64)
    async with billing.session:
        billing.stage("杭州", [BillItem(amount=20, category=2)])
        billing.stage("北京", [BillItem(amount="35.79", category=1)])
        errno = None
        try:
            await billing.commit(query="记账：杭州午餐20元，北京打车35.79元")
        except (IntegrityError, OperationalError) as error:
            errno = error.orig.args[0]
    data = await snapshot(uid)
    return {"id": "rollback", "mysql_errno": errno, "data": data,
            "ok": errno == 3819 and matches(data, [], 0)}


async def api_case(client, trace, case, count=1, shared=False):
    from app.core.token import AuthHandler
    from app.agent.router import IntentRouter
    uid = await new_user()
    label, query, bills = case
    headers = {"Authorization": "Bearer " + AuthHandler().encode_login_token(uid)["access_token"],
               "Accept": "text/event-stream"}
    request = str(uuid4())
    bodies = [dict(query=query, request_id=request if shared else str(uuid4()), remember_plan=True)
              for _ in range(count)]

    async def send(body):
        response = await client.post("/agent/chat", headers=headers, json=body)
        result, _ = parse_events(response)
        return {key: result[key] for key in ("status", "code", "message")}

    trace.clear()
    start = perf_counter()
    results = await asyncio.gather(*(send(body) for body in bodies))
    elapsed = round((perf_counter() - start) * 1000)
    data = await snapshot(uid)
    receipts = (1 if shared else count) if bills else 0
    ok = matches(data, bills * (1 if shared else count), receipts)
    if count > 1:
        # A direct shortcut takes one model call per distinct submission.
        ok &= len(trace) == (1 if shared else count) and all(t["http"] == 200 for t in trace)
        if shared:
            ok &= all(r == results[0] for r in results)
    if bills:
        ok &= all(r["status"] == "success" and r["message"] in data["receipts"] for r in results)
    replay = None
    if shared and data["receipts"]:
        before = len(trace)
        replay = (await send(bodies[0]) == results[0] and before == len(trace) and await snapshot(uid) == data)
        ok &= replay
    return {"id": label, "query": query, "route": IntentRouter().classify(query).intent.value,
            "count": count, "elapsed_ms": elapsed, "model": trace.copy(), "results": results,
            "expected": bills * (1 if shared else count), "data": data, "replay": replay, "ok": ok}


async def run(name, output):
    from app.config.db_config import async_engine, async_session_factory
    from app.agent.model import factory
    from main import app

    if async_engine.url.database != name:
        raise RuntimeError("Refusing to run outside the temporary database")
    trace = []
    rows = []

    async def track(response):
        await response.aread()
        msg = response.json()["choices"][0]["message"] if response.is_success else {}
        trace.append({"http": response.status_code, "calls": [t["function"] for t in msg.get("tool_calls") or []]})

    factory._async_client.event_hooks["response"].append(track)
    try:
        async with async_session_factory() as session:
            info = (await session.execute(text(
                "SELECT DATABASE(), VERSION(), @@transaction_isolation, "
                "(SELECT version_num FROM alembic_version), "
                "(SELECT engine FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='bills')"
            ))).one()
            if info[0] != name or info[4] != "InnoDB":
                raise RuntimeError("Unexpected test database")
            print("Database:", tuple(info[1:]), flush=True)
        with (output / "predictions.jsonl").open("x", encoding="utf-8") as file:
            def record(row):
                print(row["id"], row["ok"], len(row["data"]["bills"]), len(row.get("model", [])), flush=True)
                rows.append(row)
                print(json.dumps(row, ensure_ascii=False), file=file, flush=True)

            for shared in (True, False):
                record(await database_race(shared))
                record(await database_race(shared, mixed=True))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://eval") as client:
                for _ in range(3):
                    for case in CASES:
                        record(await api_case(client, trace, case))
                for shared in (True, False):
                    case = ("api_shared" if shared else "api_distinct", *CASES[0][1:])
                    record(await api_case(client, trace, case, 4, shared))
            record(await rollback_case())
        return {"mysql": info[1], "isolation": info[2], "migration": info[3], "engine": info[4],
                "model_calls": sum(len(row.get("model", [])) for row in rows),
                "concurrent_calls": {r["id"]: len(r["model"]) for r in rows if r.get("count", 1) > 1},
                "passed": sum(row["ok"] for row in rows), "groups": len(rows)}
    finally:
        await factory.close_model_clients()
        await async_engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    server = Path(shutil.which("llama-server") or "llama-server")
    model = BASE / "models/qwen3.5-0.8b.gguf"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8080))
    output.mkdir(parents=True, exist_ok=False)
    options = ["--host", "127.0.0.1", "--port", "8080", "--alias", "qwen", "--parallel", "4",
               "-c", "16384", "--reasoning", "off", "-ngl", "0", "--seed", "20261214"]
    metadata = {"server_sha256": fingerprint(server), "model_sha256": fingerprint(model),
                "source_sha256": {path: fingerprint(BASE / path) for path in (
                    "evaluation/billing_live.py", "app/services/smart_billing.py",
                    'app/services/billing_validation.py', 'app/services/receipts.py', 'app/services/chat_submissions.py', 'app/routers/chat_stream.py', 'app/services/billing_guide.py', "app/routers/agent.py",
                    "app/agent/router.py", "app/agent/operation/agent.py", "app/agent/operation/tools/smart_bill.py",
                    "app/agent/prompts/operation_prompt.txt", "app/agent/model/factory.py")},
                "model": model.name, "options": options, "transport": "ASGI POST /agent/chat"}
    with temporary_database() as name, ModelServer(
        [str(server), "-m", str(model), *options], 8080, output / "model.log"
    ):
        summary = asyncio.run(run(name, output))
    (output / "summary.json").write_text(json.dumps({**metadata, **summary}, indent=2), encoding="utf-8")
    print(summary)
    if summary["passed"] != summary["groups"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
