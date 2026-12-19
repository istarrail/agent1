"""Run paired guide retrieval trials with one corpus, embedding model, and answer model."""

import argparse
import asyncio
import json
import socket
from pathlib import Path
from time import perf_counter

import httpx
from langchain_chroma import Chroma
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from app.agent.travel.services.document_ids import split_guide_documents
from app.agent.travel.services.guide_retrieval import STRATEGIES, GuideRetriever
from app.agent.travel.services.rag_evidence import evidence_lines, live_data_notice
from app.agent.travel.services.rag_service import answer_from_lines
from app.agent.utils.file_handler import txt_loader_by_city
from evaluation.execute import BASE, ModelServer, fingerprint
from evaluation.metrics import percentile
from evaluation.run import read_jsonl


CORPUS = BASE / "app/agent/data/china_city_guide.txt"
DATASETS = [BASE / "evaluation/datasets/v2/rag.jsonl", BASE / "evaluation/datasets/rag_static_no_answer.jsonl"]


async def measure(case, strategy, retriever, model, seed):
    query = case["query"]
    gold = set(case["relevant_ids"])
    expected = case.get("answer")
    started = perf_counter()
    notice = live_data_notice(query)
    passages = [] if notice else retriever.retrieve(query, strategy)
    lines = evidence_lines(passages)
    retrieval_ms = (perf_counter() - started) * 1000
    model.seed = seed
    answer, citations = (notice, []) if notice else await answer_from_lines(model, query, lines)
    latency_ms = (perf_counter() - started) * 1000
    visible = dict.fromkeys(doc.metadata["chunk_id"] for doc, _ in lines)
    rank = next((rank for rank, key in enumerate(visible, 1)
                 if any(doc.metadata["chunk_id"] == key and doc.metadata["doc_id"] in gold
                        and expected and expected in line for doc, line in lines)), None)
    return {
        "id": case["id"], "strategy": strategy, "seed": seed, "answerable": bool(gold),
        "live_notice": bool(notice), "abstained": not citations,
        "retrieved_doc_ids": list(dict.fromkeys(doc.metadata["doc_id"] for doc, _ in lines)),
        "retrieved_chunk_ids": list(visible),
        "doc_recall": len(gold & {doc.metadata["doc_id"] for doc, _ in lines}) / len(gold) if gold else None,
        "evidence_rank": rank,
        "answer_key_match": bool(expected and expected in answer) if gold else None,
        "gold_quote_match": any(c["doc_id"] in gold and expected in c["quote"] for c in citations) if gold else None,
        "answer": answer, "citations": citations,
        "retrieval_ms": round(retrieval_ms, 3), "latency_ms": round(latency_ms, 3),
    }


def summarize(rows):
    reports = {}
    for strategy in STRATEGIES:
        group = [row for row in rows if row["strategy"] == strategy]
        positives = [row for row in group if row["answerable"]]
        static = [row for row in group if not row["answerable"] and not row["live_notice"]]
        live = [row for row in group if row["live_notice"]]
        reports[strategy] = {
            "samples": len(group), "answerable": len(positives), "static_no_answer": len(static), "live": len(live),
            "doc_recall_at_5": sum(row["doc_recall"] for row in positives) / len(positives),
            "evidence_hits": sum(row["evidence_rank"] is not None for row in positives),
            "evidence_mrr_at_5": sum(1 / row["evidence_rank"] for row in positives if row["evidence_rank"]) / len(positives),
            "answer_key_matches": sum(row["answer_key_match"] for row in positives),
            "gold_quote_matches": sum(row["gold_quote_match"] for row in positives),
            "false_abstentions": sum(row["abstained"] for row in positives),
            "static_abstentions": sum(row["abstained"] for row in static),
            "live_abstentions": sum(row["abstained"] for row in live),
            "active_retrieval_p95_ms": percentile([r["retrieval_ms"] for r in group if not r["live_notice"]], .95),
            "p95_ms": percentile([r["latency_ms"] for r in group], .95),
        }
    return reports


async def run(args):
    cases = [case for path in DATASETS for case in read_jsonl(path)]
    assert len({case["id"] for case in cases}) == len(cases)
    for port in (args.port, args.port + 1):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {
        "inputs": {str(path.relative_to(BASE).as_posix()): fingerprint(path) for path in [CORPUS, *DATASETS]},
        "models": {path.name: fingerprint(path) for path in (args.model, args.embedding)},
        "server_sha256": fingerprint(args.server), "seed": args.seed, "repeats": args.repeats,
        "cases": len(cases), "strategies": STRATEGIES, "temperature": 0,
        "source": {path: fingerprint(BASE / path) for path in (
            "evaluation/guide_retrieval_ablation.py", "app/agent/travel/services/guide_retrieval.py",
            "app/agent/travel/services/rag_evidence.py", "app/agent/travel/services/rag_service.py",
            "app/agent/travel/services/document_ids.py",
        )},
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    chat = [str(args.server.resolve()), "-m", str(args.model.resolve()), "--host", "127.0.0.1",
            "--port", str(args.port), "--alias", "qwen", "--parallel", "1", "-c", "4096", "--reasoning", "off"]
    embedding = [str(args.server.resolve()), "-m", str(args.embedding.resolve()), "--host", "127.0.0.1",
                 "--port", str(args.port + 1), "--alias", "m3e", "--embedding", "--pooling", "mean",
                 "--parallel", "1", "-b", "512", "-ub", "512"]
    rows = []
    with (ModelServer(chat, args.port, args.output / "chat.log") as chat_server,
          ModelServer(embedding, args.port + 1, args.output / "embedding.log") as embedding_server,
          httpx.Client(trust_env=False) as sync,
          (args.output / "predictions.jsonl").open("w", encoding="utf-8") as predictions):
        embeddings = OpenAIEmbeddings(model="m3e", base_url=embedding_server.url + "/v1", api_key="local",
                                      check_embedding_ctx_length=False, http_client=sync, max_retries=0, timeout=30)
        store = Chroma(collection_name="guide-eval", embedding_function=embeddings)
        docs = split_guide_documents(txt_loader_by_city(str(CORPUS)), CORPUS)
        store.add_documents(docs, ids=[doc.metadata["chunk_id"] for doc in docs])
        retriever = GuideRetriever(store.similarity_search_with_score, store)
        async with httpx.AsyncClient(trust_env=False) as model_http:
            model = ChatOpenAI(model="qwen", base_url=chat_server.url + "/v1", api_key="local",
                               temperature=0, max_retries=0, timeout=30, http_async_client=model_http)
            for strategy in STRATEGIES:
                await measure(cases[0], strategy, retriever, model, args.seed)
            for repeat in range(args.repeats):
                for index, case in enumerate(cases):
                    offset = (index + repeat) % len(STRATEGIES)
                    for strategy in STRATEGIES[offset:] + STRATEGIES[:offset]:
                        row = await measure(case, strategy, retriever, model, args.seed + repeat)
                        rows.append(row)
                        predictions.write(json.dumps(row, ensure_ascii=False) + "\n")
                    predictions.flush()
                print(f"Completed repeat {repeat + 1}/{args.repeats}", flush=True)
    summary = summarize(rows)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("server", "model", "embedding", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18086)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261214)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    asyncio.run(run(args))
