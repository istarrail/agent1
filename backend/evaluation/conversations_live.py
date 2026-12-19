"""Run held-out conversations through the local chat API and verify persistent effects."""
import argparse
import asyncio
import json
import os
import random
import re
import shutil
import socket
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import select, text

from evaluation.api_ablation import parse_events
from evaluation.billing_live import new_user, snapshot, temporary_database
from evaluation.execute import BASE, ModelServer, fingerprint
from evaluation.fixtures import planning_data
from evaluation.metrics import has_time_conflict
from evaluation.run import read_jsonl

DATASET = BASE / "evaluation/datasets/conversations_v1.jsonl"
GENERALIZATION = DATASET.with_name("generalization_v1.jsonl")
CORPUS = BASE / "app/agent/data/china_city_guide.txt"
SEED = 20261214


def load_cases(dataset=DATASET):
    cases = read_jsonl(dataset)
    sources = [*DATASET.parent.rglob("*.jsonl"), BASE / "app/agent/data/slot_example.jsonl"]
    previous = {turn["query"].strip() for path in sources if path != dataset
                for item in read_jsonl(path) for turn in item.get("turns", [item]) if turn.get("query")}
    queries = [t["query"].strip() for c in cases for t in c["turns"]]
    if len(set(queries)) != len(queries) or previous.intersection(queries):
        raise ValueError("Repeated evaluation input")
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Repeated scenario ID")
    return cases


async def state(uid):
    from app.config.db_config import async_session_factory
    from app.models import PlanningDraft, PlanningSubmission
    result = await snapshot(uid)
    async with async_session_factory() as db:
        drafts = list(await db.scalars(select(PlanningDraft).where(PlanningDraft.user_id == uid)))
        result["drafts"] = [{"thread_id": d.thread_id, "revision": d.revision,
                             "constraints": d.constraints} for d in drafts]
        result["plans"] = len((await db.scalars(select(PlanningSubmission).where(
            PlanningSubmission.user_id == uid))).all())
    return result


def check(turn, expected, http, result, before, after, previous_ref):
    failures = []
    def require(condition, reason):
        if not condition:
            failures.append(reason)

    require(http == turn.get("http", 200), "http")
    for key in ("bills", "cities", "trips"):
        require(after[key] == expected[key], key)
    require(len(after["receipts"]) == expected["receipts"], "receipts")
    status = result.get("status")
    message = result.get("message", "")
    data = result.get("data") or {}
    if "http" in turn:
        require(before == after, "rejected_request_changed_state")
        return failures
    if "plan" in turn:
        ref = data.get("draft") or {}
        require(len(after["drafts"]) == 1 and after["plans"] == expected["plans"], "draft_count")
        if after["drafts"]:
            saved = after["drafts"][0]
            require(saved["revision"] == ref.get("revision") == expected["plans"]
                    and ref.get("thread_id") == saved["thread_id"], "revision")
            if previous_ref:
                require(previous_ref["thread_id"] == saved["thread_id"], "thread")
            for field, value in turn["plan"].items():
                require(saved["constraints"].get(field) == value, field)
        if "missing" in turn:
            require(status == "clarification" and turn["missing"] in data.get("missing_fields", []), "missing")
        else:
            days = data.get("itinerary", [])
            require(status == "success" and len(days) == turn["plan"]["days"]
                    and 0 < data.get("total_cost", 0) <= turn["plan"]["budget"]
                    and not has_time_conflict(days), "itinerary")
    else:
        require(before["drafts"] == after["drafts"] and before["plans"] == after["plans"], "unwanted_draft")
    if turn.get("no_write") or turn.get("reject"):
        require(before == after, "unexpected_write")
    if (turn.get("no_write") or turn.get("reject")) and "total" not in turn:
        require(status in ("clarification", "no_solution") or (
            status == "success" and not turn.get("reject") and bool(message.strip())), "response")
    elif turn.get("abstain"):
        require(status == "no_solution" and result.get("code") == "insufficient_evidence"
                and not result.get("citations"), "abstention")
    elif "plan" not in turn:
        require(status == "success", "status")
    if "bills" in turn:
        require(len(after["receipts"]) == len(before["receipts"]) + 1
                and any(receipt in message and after["receipts"].count(receipt) > before["receipts"].count(receipt)
                        for receipt in after["receipts"]),
                "missing_confirmation")
    if "total" in turn:
        prefix = (r"(?:总计|合计|总共|累计|一共)(?:花了|为|是)?[：:\s]*"
                  if turn.get("no_write") else r"(?:总计|合计|总共|累计)\s*")
        require(re.search(prefix + re.escape(turn["total"]) + r"(?:\.00?)?元", message),
                "total")
    if turn.get("guide"):
        citations = result.get("citations") or []
        require(any(c.get("quote") and c["quote"] in message and c.get("source") == CORPUS.name
                    and any(k in c["quote"] for k in turn.get("keywords", [""])) for c in citations), "citation")
    return failures


async def conversation(client, case, trace):
    from app.core.constants import CITY_ADCODE_MAP
    from app.core.token import AuthHandler
    uid = await new_user()
    headers = {"Accept": "text/event-stream",
               "Authorization": "Bearer " + AuthHandler().encode_login_token(uid)["access_token"]}
    refs, rows = [], []
    billing_ref = None
    expected = dict(bills=[], receipts=0, plans=0, cities=[], trips=[])
    for index, turn in enumerate(case["turns"]):
        body = {"query": turn["query"], "request_id": str(uuid4()), "remember_plan": True}
        if billing_ref:
            body["billing_ref"] = billing_ref
        if "plan" in turn and not index:
            body["mode"] = "travel_plan"
        if "revision" in turn:
            body["revision"] = turn["revision"]
        if refs:
            body.update(refs[0] if turn.get("stale") else refs[-1])
        if turn.get("stale") and len(refs) < 2:
            rows.append({"query": turn["query"], "failures": ["no_prior_version"]})
            continue
        if "plan" in turn:
            expected["plans"] += 1
        if "bills" in turn:
            expected["receipts"] += 1
            expected["bills"].extend((CITY_ADCODE_MAP[c], amount, cat) for c, amount, cat in turn["bills"])
            expected["bills"].sort()
        codes = set(expected["cities"]) | {b[0] for b in expected["bills"]}
        expected["cities"] = expected["trips"] = sorted(codes | {CITY_ADCODE_MAP[c] for c in turn.get("light", [])})
        before = await state(uid)
        trace.clear()
        start = perf_counter()
        response = await client.post("/agent/chat", headers=headers, json=body)
        elapsed = round((perf_counter() - start)*1000)
        result, stages = parse_events(response) if response.status_code == 200 else ({}, [])
        after = await state(uid)
        failures = check(turn, expected, response.status_code, result, before, after, refs[-1] if refs else None)
        data = result.get("data") or {}
        if data.get("billing_ref"):
            billing_ref = data["billing_ref"]
        if data.get("draft"):
            refs.append(data["draft"])
        rows.append({"query": turn["query"], "http": response.status_code, "status": result.get("status"),
                     "code": result.get("code"), "message": result.get("message"), "stages": stages,
                     "citations": result.get("citations"), "actions": data.get("actions"),
                     "source": data.get("source"), "side_effects": result.get("side_effects"),
                     "tools": trace.copy(), "ms": elapsed,
                     "days": len(data.get("itinerary", [])), "cost": data.get("total_cost"),
                     "state": after, "failures": failures})
    return {"id": case["id"], "group": case["group"], "turns": rows,
            "ok": all(not row["failures"] for row in rows)}


def summarize(rows):
    groups = {}
    for key in dict.fromkeys(row["group"] for row in rows):
        subset = [row for row in rows if row["group"] == key]
        groups[key] = [sum(row["ok"] for row in subset), len(subset)]
    turns = [t for row in rows for t in row["turns"]]
    return {"groups": groups, "conversations": len(rows), "passed": sum(row["ok"] for row in rows),
            "turns": len(turns), "passed_turns": sum(not t["failures"] for t in turns),
            "incomplete_success": sum(bool(t["failures"]) and t.get("status") == "success" for t in turns),
            "unexpected_writes": sum("unexpected_write" in t["failures"] for t in turns)}


async def run(name, cases, output, metadata):
    from app.config.db_config import async_engine
    from app.agent.model import factory
    from app.agent.utils.config_handler import chroma_config
    from app.agent.travel.services import travel_plan_tool
    from app.agent.travel.services.vector_store import VectorStoreService
    from main import app

    async def fixed_data(cons):
        return planning_data(cons["start_city"], cons["target_city"])

    trace = []
    async def capture(response):
        if response.request.url.path.endswith("/chat/completions") and response.is_success:
            await response.aread()
            message = response.json()["choices"][0]["message"]
            trace.append([t["function"]["name"] for t in message.get("tool_calls") or []])

    if async_engine.url.database != name:
        raise RuntimeError("Unexpected database")
    try:
        async with async_engine.connect() as conn:
            db, version, revision = (await conn.execute(text(
                "SELECT DATABASE(), VERSION(), (SELECT version_num FROM alembic_version)"))).one()
            if name != db:
                raise RuntimeError("Unexpected schema")
            metadata.update(mysql=version, migration=revision)
        index = BASE / ".tmp" / ("conversations-" + uuid4().hex)
        index.mkdir(parents=True)
        chroma_config.update(persist_directory=str(index), md5_hex_store=str(index / "loaded.txt"))
        store = VectorStoreService()
        store.load_document()
        metadata["chunks"] = len(store.vector_store.get(include=[])["ids"])
        metadata["examples"] = store.load_slot_examples()
        if not metadata["chunks"] or not metadata["examples"]:
            raise RuntimeError("Empty guide or example index")
        (output / "manifest.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        factory._async_client.event_hooks["response"].append(capture)
        rows = []
        with (patch.object(travel_plan_tool, "load_data", fixed_data),
              (output / "predictions.jsonl").open("x", encoding="utf-8") as f):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://eval") as client:
                for case in cases:
                    row = await conversation(client, case, trace)
                    rows.append(row)
                    print(json.dumps(row, ensure_ascii=False), file=f, flush=True)
                    print(row["id"], row["ok"], flush=True)
        return summarize(rows)
    finally:
        await factory.close_model_clients()
        await async_engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--generalization", action="store_true", help="Run the independent generalization set")
    group.add_argument("--fresh", action="store_true", help="Run the additional category, batch and revision cases")
    args = parser.parse_args()
    output = args.output
    dataset = GENERALIZATION if args.generalization else DATASET
    if args.fresh:
        dataset = DATASET.with_name("fresh_v2.jsonl")
    cases = load_cases(dataset)
    for port in (8080, 8081):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    output.mkdir(parents=True, exist_ok=False)
    os.environ.update(LLM_API_BASE="http://127.0.0.1:8080/v1", LLM_MODEL="qwen", TRACORD_GUIDE_RETRIEVAL="dense")
    random.seed(SEED)
    server = Path(shutil.which("llama-server") or "llama-server")
    qwen, m3e = BASE / "models/qwen3.5-0.8b.gguf", BASE / "models/m3e-small.gguf"
    flags = [str(server), "--host", "127.0.0.1", "-ngl", "0", "--parallel", "1"]
    chat = [*flags, "-m", str(qwen), "--port", "8080", "--alias", "qwen", "--reasoning", "off",
            "--seed", str(SEED), "-c", "4096"]
    emb = [*flags, "-m", str(m3e), "--port", "8081", "--alias", "m3e", "--embedding",
           "--pooling", "mean", "-b", "512", "-ub", "512"]
    sources = [Path(__file__), BASE / "evaluation/fixtures.py", BASE / "app/routers/agent.py",
               BASE / "app/services/smart_billing.py", BASE / "app/agent/router.py",
               BASE / "app/services/billing_intents.py", BASE / "app/models/bill_submissions.py",
               BASE / "app/services/billing_amounts.py", BASE / "app/agent/operation/tools/bills.py",
               BASE / "app/services/billing_memory.py", BASE / "app/schemas/agent.py",
               BASE / "app/services/billing_batches.py",
               BASE / "app/services/planning_drafts.py", BASE / "app/agent/travel/services/travel_plan_tool.py",
               BASE / "app/agent/operation/tools/cities.py", BASE / "app/crud/trips.py",
               BASE / "app/agent/travel/services/rag_evidence.py", BASE / "app/agent/operation/agent.py",
               BASE / "app/agent/data/slot_example.jsonl", BASE / "evaluation/billing_live.py",
               BASE / "app/agent/travel/services/planning_revision.py", BASE / "app/agent/prompts/operation_prompt.txt",
               BASE / "app/agent/tracord_agent.py", BASE / "app/agent/model/factory.py", dataset, CORPUS]
    sources.extend(BASE / name for name in ['app/services/billing_validation.py', 'app/services/receipts.py', 'app/services/chat_submissions.py', 'app/routers/chat_stream.py', 'app/services/billing_guide.py'])
    metadata = {"dataset": dataset.name, "seed": SEED, "models": {p.name: fingerprint(p) for p in (qwen, m3e, server)},
                "sha256": {p.relative_to(BASE).as_posix(): fingerprint(p) for p in sources},
                "transport": "ASGI /agent/chat", "planning_data": "evaluation.fixtures.planning_data"}
    with (temporary_database() as name, ModelServer(chat, 8080, output / "chat.log"),
          ModelServer(emb, 8081, output / "embedding.log")):
        result = asyncio.run(run(name, cases, output, metadata))
    (output / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main()
