"""Measure production Supervisor harness behavior with real local routing and isolated child fixtures."""

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path
import socket
import time
from uuid import uuid4

import httpx
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from pydantic import PrivateAttr

from app.agent.contracts import AgentStatus, stream_results
from app.agent.observability import recovery_sink
from app.agent.results import failure
from app.agent.router import Intent, RouteDecision
from app.agent.tracord_agent import TracordAgent
from evaluation.execute import BASE, ModelServer, fingerprint
from evaluation.metrics import percentile
from evaluation.run import read_jsonl


CHILDREN = ("travel", "operation", "chat")
SCENARIOS = ("clean", "wrong_first_route", "transient_target_timeout", "permanent_failure")
DATASET = BASE / "evaluation/datasets/harness_v1.jsonl"
POLICIES = {
    "off": (False, False),
    "reroute": (True, False),
    "reroute_and_retry": (True, True),
}


class RoutingModel(ChatOpenAI):
    _forced_first: str | None = PrivateAttr(default=None)
    _choices: list[list[str]] = PrivateAttr(default_factory=list)
    _served_choices: list[list[str]] = PrivateAttr(default_factory=list)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        output = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        message = output.generations[0].message
        self._choices.append([call["name"] for call in message.tool_calls])
        if self._forced_first is not None and len(self._choices) == 1:
            output.generations[0].message = message = AIMessage(content="", tool_calls=[{
                "name": self._forced_first + "_agent_tool", "args": {}, "id": str(uuid4()),
            }])
        self._served_choices.append([call["name"] for call in message.tool_calls])
        return output


class Child:
    def __init__(self, name, target, scenario, calls, expected):
        self.name, self.target, self.scenario = name, target, scenario
        self.calls, self.expected = calls, expected

    async def ainvoke(self, *_args, **_kwargs):
        attempt = {"child": self.name, "outcome": "ok"}
        self.calls.append(attempt)
        if self.scenario == "transient_target_timeout" and len(self.calls) == 1 and self.name == self.target:
            attempt["outcome"] = "timeout"
            raise TimeoutError("injected first call timeout")
        if self.scenario == "permanent_failure" or self.name != self.target:
            attempt["outcome"] = "unavailable" if self.scenario == "permanent_failure" else "wrong_route"
            reply = failure(attempt["outcome"], "fixture rejected the request")
        else:
            reply = self.expected
        return {"messages": [AIMessage(content=reply)]}


async def measure(case, scenario, policy, model, seed):
    target = case["intent"]
    forced = None
    if scenario == "wrong_first_route":
        forced = CHILDREN[(CHILDREN.index(target) + 1) % len(CHILDREN)]
    elif scenario == "transient_target_timeout":
        forced = target
    model.seed = seed
    model._forced_first = forced
    model._choices.clear()
    model._served_choices.clear()

    calls = []
    expected = f"fixture success for {case['id']} via {target}"
    children = {name: Child(name, target, scenario, calls, expected) for name in CHILDREN}
    enabled, retry_child_timeouts = POLICIES[policy]
    agent = TracordAgent(
        None, None, None, 1, model=model, harness=enabled, children=children,
        retry_child_timeouts=retry_child_timeouts,
    )
    # This component benchmark exercises Supervisor even if production now routes a case directly.
    agent.intent_router.classify = lambda *_: RouteDecision(Intent.SUPERVISOR, 0.45, "evaluation")
    outcomes = {}
    recovery = []
    token = stream_results.set(outcomes)
    recovery_token = recovery_sink.set(recovery.append)
    started = time.perf_counter()
    try:
        response = "".join([chunk async for chunk in agent.execute_stream(case["query"])])
    finally:
        recovery_sink.reset(recovery_token)
        stream_results.reset(token)
    outcome = outcomes.get(response)
    return {
        "id": case["id"], "seed": seed, "expected_child": target, "scenario": scenario,
        "policy": policy, "harness": enabled, "forced_first_child": forced, "calls": calls,
        "supervisor_reselections": recovery.count("supervisor_reselection"),
        "child_timeout_retries": recovery.count("child_timeout_retry"),
        "invalid_route_retries": recovery.count("invalid_route_retry"),
        "raw_model_choices": model._choices.copy(), "executed_model_choices": model._served_choices.copy(),
        "status": outcome.status.value if outcome else None,
        "result_code": outcome.code if outcome else None,
        "success": response == expected,
        "controlled_failure": bool(outcome and outcome.status in (AgentStatus.TOOL_ERROR, AgentStatus.MODEL_ERROR)),
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def summarize(rows):
    summaries = {}
    for scenario in SCENARIOS:
        groups = {}
        for policy in POLICIES:
            group = [row for row in rows if row["scenario"] == scenario and row["policy"] == policy]
            counts = Counter(row["success"] for row in group)
            exhausted = sum(row["controlled_failure"] for row in group)
            duplicate_failures = 0
            for row in group:
                failed = [call["child"] for call in row["calls"] if call["outcome"] != "ok"]
                duplicate_failures += len(failed) != len(set(failed))
            latencies = [row["latency_ms"] for row in group]
            groups[policy] = {
                "samples": len(group), "successes": counts[True], "controlled_failures": exhausted,
                "requests_with_reselection": sum(row["supervisor_reselections"] > 0 for row in group),
                "supervisor_reselections": sum(row["supervisor_reselections"] for row in group),
                "requests_with_timeout_retry": sum(row["child_timeout_retries"] > 0 for row in group),
                "child_timeout_retries": sum(row["child_timeout_retries"] for row in group),
                "invalid_route_retries": sum(row["invalid_route_retries"] for row in group),
                "terminal_invalid_routes": sum(row["result_code"] == "invalid_route" for row in group),
                "requests_without_child_calls": sum(not row["calls"] for row in group),
                "duplicate_failures": duplicate_failures,
                "p50_ms": round(percentile(latencies, .5), 1),
                "p95_ms": round(percentile(latencies, .95), 1),
            }
        summaries[scenario] = groups
    return summaries


async def run(args):
    cases = read_jsonl(DATASET)
    if args.limit:
        cases = cases[:args.limit]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", args.port))
    args.output.mkdir(parents=True, exist_ok=False)
    command = [
        str(args.server), "-m", str(args.model.resolve()), "--host", "127.0.0.1", "--port", str(args.port),
        "--alias", "qwen", "--parallel", "1", "-c", "4096", "--reasoning", "off", "-ngl", str(args.gpu_layers),
    ]
    metadata = {
        "dataset_sha256": fingerprint(DATASET), "model_sha256": fingerprint(args.model),
        "model_file": args.model.name, "server_sha256": fingerprint(args.server),
        "repeats": args.repeats, "case_count": len(cases), "first_seed": args.seed,
        "temperature": 0, "gpu_layers_requested": args.gpu_layers,
        "route_entrypoint": "force_supervisor",
        "policies": POLICIES,
        "source_hashes": {path: fingerprint(BASE / path) for path in (
            "evaluation/harness_ablation.py", "app/agent/tracord_agent.py", "app/agent/middleware.py",
            "app/agent/prompts/intent_prompt.txt", "app/agent/observability.py", "app/agent/router.py",
        )},
    }
    (args.output / "manifest.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    rows = []
    with ModelServer(command, args.port, args.output / "model.log") as server, (
        args.output / "predictions.jsonl"
    ).open("w", encoding="utf-8") as predictions:
        async with httpx.AsyncClient(trust_env=False) as client:
            model = RoutingModel(
                model="qwen", base_url=server.url + "/v1", api_key="local", temperature=0,
                max_tokens=256, max_retries=0, timeout=30, http_async_client=client,
            )
            # Warm the local inference server before timing paired trials.
            await model.ainvoke("Reply in one word: ready?")
            for repeat in range(args.repeats):
                for index, case in enumerate(cases):
                    policies = tuple(POLICIES)
                    for scenario_index, scenario in enumerate(SCENARIOS):
                        offset = (repeat + index + scenario_index) % len(policies)
                        order = policies[offset:] + policies[:offset]
                        for policy in order:
                            row = await measure(case, scenario, policy, model, args.seed + repeat)
                            predictions.write(json.dumps(row, ensure_ascii=False) + "\n")
                            predictions.flush()
                            rows.append(row)
                    print(f"repeat={repeat + 1} {index + 1}/{len(cases)} {case['id']}", flush=True)
    summary = summarize(rows)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, required=True, help="Path to llama-server executable")
    parser.add_argument("--model", type=Path, default=BASE / "models/qwen3.5-0.8b.gguf")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18082)
    parser.add_argument("--gpu-layers", type=int, default=0)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--limit", type=int, help="Run a subset for smoke testing")
    args = parser.parse_args()
    if args.repeats < 1 or (args.limit is not None and args.limit < 1):
        parser.error("--repeats and --limit must be positive")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
