"""Compare first dispatch, without giving the supervisor gold-label feedback."""
import argparse
import asyncio
import json
import math
import shutil
import socket
from pathlib import Path
from time import perf_counter

import httpx
from langchain_core.messages import AIMessage
from langchain_openai import OpenAIEmbeddings

from app.agent.router import Intent, IntentRouter, RouteDecision
from app.agent.tracord_agent import TracordAgent
from evaluation.execute import BASE, ModelServer, fingerprint
from evaluation.harness_ablation import CHILDREN, RoutingModel
from evaluation.metrics import percentile
from evaluation.run import read_jsonl


FILES = ("harness_v1", "route_extra", "v2/intent_slots")
ANCHORS = {
    "travel": ["请设计一份自驾游行程", "哪里能品尝本地小吃", "适合拍照的景区有哪些",
               "一家三口带孩子去玩三天怎么走", "我从合肥到黄山，想花一千元度假"],
    "operation": ["帮我记录买东西的费用", "我在这次旅途上花了多少钱", "把我的足迹添加到地图",
                  "我过去都到过什么城市", "打开我之前的账单"],
    "chat": ["你好呀，见到你真开心", "随便说点有趣的事", "能和我聊一会吗",
             "给我讲段笑话解解闷", "累了想找人倾诉"],
}
SNAPSHOT = BASE / "evaluation/datasets/route_baseline.json"


def direct(query):
    decision = IntentRouter().classify(query)
    if decision.confidence < .9:
        return None
    return {
        Intent.TRAVEL_PLAN: "travel", Intent.TRAVEL_RAG: "travel", Intent.CHAT: "chat",
        Intent.BILL_QUERY: "operation", Intent.BILLING: "operation", Intent.CITY_OPERATION: "operation",
    }.get(decision.intent)


def unit(v):
    norm = math.sqrt(sum(x*x for x in v))
    return [x / norm for x in v]


def nearest(vector, anchors):
    scores = {label: max(sum(x*y for x, y in zip(vector, v, strict=True)) for v in vectors)
              for label, vectors in anchors.items()}
    first, second, _ = sorted(scores, key=scores.get, reverse=True)
    return first, round(scores[first], 5), round(scores[first] - scores[second], 5)


class Recorder:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    async def ainvoke(self, *args, **kwargs):
        self.calls.append(self.name)
        return {"messages": [AIMessage(content=self.name)]}


async def dispatch(model, query):
    calls = []
    model._choices.clear()
    model._served_choices.clear()
    children = {name: Recorder(name, calls) for name in CHILDREN}
    agent = TracordAgent(None, None, None, 1, children=children, model=model)
    agent.intent_router.classify = lambda *_: RouteDecision(Intent.SUPERVISOR, .45, "comparison")
    start = perf_counter()
    answer = "".join([part async for part in agent.execute_stream(query)])
    elapsed = round((perf_counter() - start) * 1000, 2)
    return (answer if calls == [answer] else None), model._choices.copy(), elapsed


def summary(rows):
    result = {}
    for dataset in FILES:
        group = [r for r in rows if r["dataset"] == dataset]
        methods = ["old_rules", "rules", "embedding"]
        if "supervisor" in group[0]:
            methods += ["supervisor", "old_pipeline", "pipeline"]
        metrics = {}
        for method in methods:
            answered = [r for r in group if r[method] is not None]
            metrics[method] = {
                "selected": len(answered),
                "correct": sum(r[method] == r["target"] for r in answered),
                "wrong_operation": sum(r[method] == "operation" and r["target"] != "operation" for r in answered),
            }
            if method in ("supervisor", "old_pipeline", "pipeline"):
                rule = {"old_pipeline": "old_rules", "pipeline": "rules"}.get(method)
                used = [r for r in group if not rule or not r[rule]]
                metrics[method]["model_calls"] = sum(len(r["choices"]) for r in used)
                metrics[method]["first_try_correct"] = sum(
                    (bool(rule and r[rule]) or len(r["choices"]) == 1) and r[method] == r["target"]
                    for r in group)
                metrics[method]["p95_ms"] = percentile(
                    [0 if rule and r[rule] else r["supervisor_ms"] for r in group], .95)
        result[dataset] = {"size": len(group), "methods": metrics,
                           "embedding_p95_ms": percentile([r["embedding_ms"] for r in group], .95)}
    return result


async def run(output, port):
    paths = {key: BASE / f"evaluation/datasets/{key}.jsonl" for key in FILES}
    cases = [(key, case) for key, path in paths.items() for case in read_jsonl(path)]
    inputs = {key: fingerprint(path) for key, path in paths.items()}
    if output is None:
        with SNAPSHOT.open("x", encoding="utf-8") as file:
            json.dump({"inputs": inputs, "router": fingerprint(BASE / "app/agent/router.py"),
                       "direct": {c["id"]: choice for _, c in cases if (choice := direct(c["query"]))}},
                      file, indent=2)
        return
    baseline = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    if baseline["inputs"] != inputs:
        raise ValueError("The frozen rule predictions do not match these inputs")
    server = Path(shutil.which("llama-server") or "llama-server")
    qwen = BASE / "models/qwen3.5-0.8b.gguf"
    m3e = BASE / "models/m3e-small.gguf"
    for p in (port, port+1):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", p))
    output.mkdir(parents=True, exist_ok=False)
    settings = ["--host", "127.0.0.1", "--parallel", "1", "-ngl", "0"]
    chat = [str(server), "-m", str(qwen), *settings, "--port", str(port), "--alias", "qwen",
            "-c", "4096", "--reasoning", "off"]
    emb = [str(server), "-m", str(m3e), *settings, "--port", str(port+1), "--alias", "m3e",
           "--embedding", "--pooling", "mean", "-b", "512", "-ub", "512"]
    seed = 20261214
    manifest = {"inputs": inputs, "seed": seed, "max_tokens": 96, "temperature": 0, "gpu_layers": 0,
                "sha256": {p.name: fingerprint(p) for p in (server, qwen, m3e, SNAPSHOT, Path(__file__),
                           BASE / "app/agent/router.py", BASE / "app/agent/tracord_agent.py",
                           BASE / "app/agent/prompts/intent_prompt.txt", BASE / "app/agent/middleware.py")}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rows = []
    with (ModelServer(chat, port, output / "chat.log") as q,
          ModelServer(emb, port+1, output / "embedding.log") as e,
          httpx.Client(trust_env=False) as sync,
          (output / "predictions.jsonl").open("x", encoding="utf-8") as file):
        embeddings = OpenAIEmbeddings(model="m3e", base_url=e.url + "/v1", api_key="local",
                                      check_embedding_ctx_length=False, http_client=sync, max_retries=0, timeout=30)
        anchors = {k: [unit(embeddings.embed_query(v)) for v in examples] for k, examples in ANCHORS.items()}
        async with httpx.AsyncClient(trust_env=False) as client:
            model = RoutingModel(model="qwen", base_url=q.url + "/v1", api_key="local",
                                 temperature=0, seed=seed, max_tokens=96, timeout=45,
                                 max_retries=0, http_async_client=client)
            await model.ainvoke("Reply in one word: ready?")
            for dataset, case in cases:
                query = case["query"]
                start = perf_counter()
                label, score, margin = nearest(unit(embeddings.embed_query(query)), anchors)
                row = dict(dataset=dataset, id=case["id"], target=case["intent"].removesuffix("_agent"),
                           embedding_ms=round((perf_counter() - start)*1000, 3), embedding=label,
                           score=score, margin=margin, old_rules=baseline["direct"].get(case["id"]),
                           rules=direct(query))
                if dataset != "v2/intent_slots":
                    selected, choices, elapsed = await dispatch(model, query)
                    row.update(supervisor=selected, choices=choices, supervisor_ms=elapsed,
                               old_pipeline=row["old_rules"] or selected, pipeline=row["rules"] or selected)
                rows.append(row)
                print(json.dumps(row), file=file, flush=True)
    (output / "summary.json").write_text(json.dumps(summary(rows), indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", action="store_true", help="Freeze the unmodified router before editing it")
    mode.add_argument("--output", type=Path)
    parser.add_argument("--port", type=int, default=18124)
    args = parser.parse_args()
    asyncio.run(run(args.output, args.port))
