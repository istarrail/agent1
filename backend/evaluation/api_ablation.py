"""Compare Harness policies through the authenticated FastAPI chat endpoint."""

import argparse
import asyncio
import json
import random
import socket
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
from langchain_openai import ChatOpenAI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from evaluation.execute import BASE, ModelServer, fingerprint
from evaluation.fixtures import planning_data
from evaluation.metrics import has_time_conflict, percentile
from evaluation.run import read_jsonl


DATASET = BASE / "evaluation/datasets/api_v1.jsonl"
POLICIES = (False, True)


class ResponseLost(Exception):
    """Inject a disconnect after a result has been computed."""


def parse_events(response):
    response.raise_for_status()
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = [frame.splitlines() for frame in response.text.strip().split("\n\n")
              if frame.startswith("event: ")]
    events = [frame[0].removeprefix("event: ") for frame in frames]
    assert events[0] == "start" and events[-2:] == ["result", "done"]
    assert events.count("result") == 1
    payloads = [json.loads(frame[1].removeprefix("data: ")) for frame in frames]
    assert all(payload["version"] == 1 for payload in payloads)
    return payloads[-2]["result"], [
        payload["stage"] for event, payload in zip(events, payloads, strict=True) if event == "stage"
    ]


def summarize(rows):
    groups = {}
    for scenario in ("all", *dict.fromkeys(row["scenario"] for row in rows)):
        groups[scenario] = {}
        for enabled in POLICIES:
            group = [row for row in rows if row["harness"] == enabled
                     and (scenario == "all" or row["scenario"] == scenario)]
            latencies = [row["latency_ms"] for row in group]
            groups[scenario]["on" if enabled else "off"] = {
                "samples": len(group),
                "verified_outcomes": sum(row["verified"] for row in group),
                "task_successes": sum(row["verified"] and row["result"]["status"] == "success" for row in group),
                "false_successes": sum(row["false_success"] for row in group),
                "bill_rows": sum(row["writes"]["bills"] for row in group),
                "draft_rows": sum(row["writes"]["drafts"] for row in group),
                "receipt_rows": sum(row["writes"]["receipts"] for row in group),
                "model_calls": sum(row["model_calls"] for row in group),
                "injected_timeouts": sum(row["injected_timeout"] for row in group),
                "response_losses": sum(row["response_lost"] for row in group),
                "p50_ms": round(percentile(latencies, .5), 1),
                "p95_ms": round(percentile(latencies, .95), 1),
            }
    return groups


async def measure(client, sessions, model, case, enabled, seed, trace):
    from app.agent import tracord_agent
    from app.agent.contracts import AgentStatus
    from app.agent.observability import recovery_sink
    from app.agent.operation import agent as operation
    from app.agent.travel.services import travel_plan_tool
    from app.core.token import AuthHandler
    from app.models import Bill, BillSubmission, PlanningDraft, PlanningSubmission, Trip, User
    from app.routers import agent as router

    async with sessions.begin() as session:
        user = User(username="evaluation", email=f"{uuid4().hex}@example.invalid", password="")
        user._password = "evaluation-only"
        session.add(user)
        await session.flush()
        user_id = user.id
    auth = AuthHandler().encode_login_token(user_id)["access_token"]
    request = {"query": case["query"], "request_id": str(uuid4())}
    is_plan = "budget" in case
    if is_plan:
        request.update(mode="travel_plan", remember_plan=True)
    headers = {"Accept": "text/event-stream", "Authorization": f"Bearer {auth}"}
    scenario = case["scenario"]
    injected = False
    operation_calls = 0
    drop = scenario == "response_lost"
    dropped_result = None
    calls_before_replay = None
    emit = router._event
    build_operation = operation.build_operation_agent
    recovery = []

    class OperationWithTimeout:
        def __init__(self, child):
            self.child = child

        async def ainvoke(self, *args, **kwargs):
            nonlocal injected, operation_calls
            operation_calls += 1
            if scenario == "pre_tool_timeout" and not injected:
                injected = True
                raise TimeoutError("evaluation: operation timed out before tool start")
            return await self.child.ainvoke(*args, **kwargs)

    def build_agent(**options):
        child = build_operation(options["city_service"], options["trip_service"],
                                options["bill_service"], options["user_id"], billing=options["billing"])
        return tracord_agent.TracordAgent(**options, model=model, harness=enabled,
                                         children={"operation": OperationWithTimeout(child)})

    async def fixtures(constraints):
        return planning_data(constraints["start_city"], constraints["target_city"],
                             "no_return" if scenario == "missing_return" else "normal")

    def drop_result(name, **payload):
        nonlocal dropped_result
        if drop and dropped_result is None and name == "result" and payload["result"]["status"] == AgentStatus.SUCCESS:
            dropped_result = payload["result"]
            raise ResponseLost
        return emit(name, **payload)

    async def read_writes():
        async with sessions() as session:
            bills = (await session.execute(select(Trip.adcode, Bill.amount, Bill.category)
                    .join(Trip, Trip.id == Bill.trip_id).where(Trip.user_id == user_id))).all()
            drafts = (await session.scalars(select(PlanningDraft).where(PlanningDraft.user_id == user_id))).all()
            receipts = sum([await session.scalar(select(func.count()).select_from(table).where(table.user_id == user_id))
                            for table in (BillSubmission, PlanningSubmission)])
            return [tuple(row) for row in bills], [(draft.thread_id, draft.revision) for draft in drafts], receipts

    trace.clear()
    model.seed = seed
    random.seed(seed)
    cutoff_writes = None
    started = perf_counter()
    with ExitStack() as stack:
        stack.enter_context(patch.object(router, "TracordAgent", build_agent))
        stack.enter_context(patch.object(travel_plan_tool, "load_data", fixtures))
        stack.enter_context(patch.object(router, "_event", drop_result))
        sink_token = recovery_sink.set(recovery.append)
        try:
            try:
                response = await client.post("/agent/chat", json=request, headers=headers)
            except ResponseLost:
                cutoff_writes = await read_writes()
                calls_before_replay = len(trace)
                response = await client.post("/agent/chat", json=request, headers=headers)
        finally:
            recovery_sink.reset(sink_token)
    elapsed = (perf_counter() - started) * 1000
    result, stages = parse_events(response)
    bills, drafts, receipts = await read_writes()
    if scenario == "missing_return":
        verified = result["code"] == "planning_data_unavailable" and not (bills or drafts or receipts)
    elif is_plan:
        data = result["data"] or {}
        itinerary = data.get("itinerary", [])
        rides = [a["vehicle"] for day in itinerary for a in day["activities"] if a["type"] == "train"]
        draft = data.get("draft", {})
        verified = (result["status"] == "success" and len(itinerary) == 2 and rides == ["G101", "G102"]
                    and 0 < data["total_cost"] <= case["budget"] and not has_time_conflict(itinerary)
                    and drafts == [(draft.get("thread_id"), 1)] and not bills and receipts == 1)
    else:
        verified = (result["status"] == "success" and bills == [
            (case["adcode"], Decimal(case["amount"]), case["category"]),
        ] and not drafts and receipts == 1)
    if drop:
        verified = (verified and result == dropped_result and cutoff_writes == (bills, drafts, receipts)
                    and len(trace) == calls_before_replay)
    return {
        "id": case["id"], "scenario": scenario, "seed": seed, "harness": enabled,
        "verified": verified, "false_success": result["status"] == "success" and not verified,
        "injected_timeout": injected, "response_lost": dropped_result is not None,
        "operation_calls": operation_calls,
        "writes": {"bills": len(bills), "drafts": len(drafts), "receipts": receipts},
        "latency_ms": round(elapsed, 3), "model_calls": len(trace), "model_trace": trace.copy(),
        "stages": stages, "recovery": recovery, "result": result,
    }


async def run(args):
    from app.core.dependencies import get_session
    from app.models import Base
    from main import app
    from app.agent.chat import agent as chat
    from app.agent.operation import agent as operation
    from app.agent.travel import agent as travel

    cases = read_jsonl(DATASET)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", args.port))
    args.output.mkdir(parents=True, exist_ok=False)
    command = [str(args.server.resolve()), "-m", str(args.model.resolve()), "--host", "127.0.0.1",
               "--port", str(args.port), "--alias", "qwen", "--parallel", "1", "-c", "4096",
               "--reasoning", "off", "-ngl", str(args.gpu_layers)]
    metadata = {
        "dataset_sha256": fingerprint(DATASET), "model_file": args.model.name,
        "model_sha256": fingerprint(args.model), "server_sha256": fingerprint(args.server),
        "repeats": args.repeats, "seed": args.seed, "temperature": 0, "gpu_layers": args.gpu_layers,
        "database": "SQLite in memory", "entrypoint": "POST /agent/chat via ASGI",
        "source_hashes": {name: fingerprint(BASE / name) for name in (
            "evaluation/api_ablation.py", "evaluation/fixtures.py", "app/routers/agent.py",
            "app/agent/tracord_agent.py", "app/agent/workflows.py", "app/services/smart_billing.py",
            "app/agent/router.py", "app/agent/operation/tools/smart_bill.py",
        )},
    }
    (args.output / "manifest.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def isolated_session():
        async with sessions() as session:
            yield session

    trace = []

    async def track(response):
        await response.aread()
        payload = json.loads(response.request.content)
        choices = response.json().get("choices", []) if response.is_success else []
        calls = choices[0].get("message", {}).get("tool_calls") or [] if choices else []
        trace.append({
            "tools": [tool["function"]["name"] for tool in payload.get("tools", [])],
            "selected": [call["function"]["name"] for call in calls],
            "http_status": response.status_code,
        })

    rows = []
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        with ModelServer(command, args.port, args.output / "model.log") as server, ExitStack() as stack:
            stack.enter_context(patch.dict(app.dependency_overrides, {get_session: isolated_session}))
            predictions = stack.enter_context((args.output / "predictions.jsonl").open("w", encoding="utf-8"))
            async with (httpx.AsyncClient(trust_env=False, event_hooks={"response": [track]}) as model_http,
                        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://eval") as client):
                model = ChatOpenAI(model="qwen", base_url=server.url + "/v1", api_key="local",
                                   temperature=0, max_tokens=256, max_retries=0, timeout=30,
                                   http_async_client=model_http)
                for module in (chat, operation, travel):
                    stack.enter_context(patch.object(module, "chat_model", model))
                await model.ainvoke("Reply in one word: ready?")
                for repeat in range(args.repeats):
                    for index, case in enumerate(cases):
                        for enabled in POLICIES if (repeat + index) % 2 == 0 else reversed(POLICIES):
                            row = await measure(client, sessions, model, case, enabled, args.seed + repeat, trace)
                            predictions.write(json.dumps(row, ensure_ascii=False) + "\n")
                            predictions.flush()
                            rows.append(row)
                        print(f"repeat={repeat + 1} case={case['id']}", flush=True)
    finally:
        await engine.dispose()
    summary = summarize(rows)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18085)
    parser.add_argument("--gpu-layers", type=int, default=0)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261214)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
