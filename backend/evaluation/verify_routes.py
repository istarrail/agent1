"""Exercise the actual TracordAgent routing loop against the paired predictions."""
import argparse
import asyncio
import json
import shutil
import socket
from pathlib import Path
from time import perf_counter

import httpx

from app.agent.tracord_agent import TracordAgent
from evaluation.execute import BASE, ModelServer, fingerprint
from evaluation.harness_ablation import CHILDREN, RoutingModel
from evaluation.route_comparison import FILES, Recorder
from evaluation.run import read_jsonl


async def verify(folder, port):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    predictions = {row["id"]: row for row in read_jsonl(folder / "predictions.jsonl") if "pipeline" in row}
    server = Path(shutil.which("llama-server") or "llama-server")
    model = BASE / "models/qwen3.5-0.8b.gguf"
    for path in (server, model, BASE / "app/agent/router.py", BASE / "app/agent/tracord_agent.py"):
        if manifest["sha256"][path.name] != fingerprint(path):
            raise ValueError(f"Changed input: {path.name}")
    cases = []
    for dataset in FILES[:2]:
        path = BASE / f"evaluation/datasets/{dataset}.jsonl"
        if fingerprint(path) != manifest["inputs"][dataset]:
            raise ValueError(f"Changed dataset: {dataset}")
        cases.extend(read_jsonl(path))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))
    command = [str(server), "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
               "--alias", "qwen", "--parallel", "1", "-c", "4096", "--reasoning", "off", "-ngl", "0"]
    with (ModelServer(command, port, folder / "verify.log") as local,
          (folder / "verified.jsonl").open("x", encoding="utf-8") as file):
        async with httpx.AsyncClient(trust_env=False) as client:
            llm = RoutingModel(model="qwen", base_url=local.url + "/v1", api_key="local",
                               temperature=manifest["temperature"], seed=manifest["seed"],
                               max_tokens=manifest["max_tokens"], timeout=45, max_retries=0,
                               http_async_client=client)
            await llm.ainvoke("Reply in one word: ready?")
            for case in cases:
                calls = []
                llm._choices.clear()
                llm._served_choices.clear()
                agent = TracordAgent(None, None, None, 1, model=llm,
                                     children={name: Recorder(name, calls) for name in CHILDREN})
                start = perf_counter()
                reply = "".join([part async for part in agent.execute_stream(case["query"])])
                row = {"id": case["id"], "target": case["intent"], "calls": calls,
                       "correct": calls == [case["intent"]] and reply == case["intent"],
                       "matches_prediction": calls == [predictions[case["id"]]["pipeline"]],
                       "model_calls": len(llm._choices), "elapsed_ms": round((perf_counter()-start)*1000, 2)}
                print(json.dumps(row), file=file, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--port", type=int, default=18124)
    args = parser.parse_args()
    asyncio.run(verify(args.folder, args.port))
