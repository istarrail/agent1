"""Run controlled component ablations against real llama.cpp models and isolated Chroma.

python -m evaluation.execute --only base
python -m evaluation.execute --preflight
"""
import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import time
import socket
from statistics import mean, stdev

import httpx
import yaml

from evaluation.metrics import summarize, has_time_conflict
from evaluation.run import read_jsonl
from app.agent.travel.services.rag_evidence import (
    EVIDENCE_RESPONSE_FORMAT, NO_EVIDENCE, evidence_lines, evidence_prompt, filter_hits,
    live_data_notice, parse_evidence_answer,
)

BASE = Path(__file__).resolve().parents[1]


def resolve_runtime_paths(config):
    runtime = config['runtime']
    for key, env in (
        ('server', 'LLAMA_SERVER'),
        ('base_model', 'TRACORD_BASE_MODEL'),
        ('embedding_model', 'TRACORD_EMBEDDING_MODEL'),
    ):
        value = os.environ.get(env) or runtime[key]
        path = Path(value).expanduser()
        if key == 'server' and len(path.parts) == 1:
            path = Path(shutil.which(str(path)) or path)
        runtime[key] = str((BASE / path).resolve())
    for experiment in config['experiments']:
        if path := experiment.get('lora'):
            experiment['lora'] = str((BASE / Path(path).expanduser()).resolve())
        else:
            experiment['lora'] = None


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def validate_dataset(root):
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    for name, metadata in manifest['files'].items():
        if hashlib.sha256((root / name).read_text(encoding='utf-8').encode()).hexdigest() != metadata['sha256']:
            raise ValueError(f'Dataset changed: {name}; publish a new version')
    if hashlib.sha256((BASE / 'app/agent/data/china_city_guide.txt').read_text(encoding='utf-8').encode()).hexdigest() != manifest['corpus_sha256']:
        raise ValueError('Guide corpus changed: regenerate and review annotations')
    cases = []
    for name, task in [('intent_slots', 'intent_slot'), ('plans', 'plan'), ('rag', 'rag')]:
        rows = read_jsonl(root / f'{name}.jsonl')
        if len({r['query'] for r in rows}) != len(rows):
            raise ValueError(f'Duplicate queries in {name}')
        if len(rows) != manifest['files'][f'{name}.jsonl']['count']:
            raise ValueError(f'Wrong dataset count: {name}')
        cases.extend(dict(r, task=task) for r in rows)
    return cases, manifest


def preflight(config, selected):
    problems = []
    for key in ('server', 'base_model', 'embedding_model'):
        if not Path(config['runtime'][key]).is_file():
            problems.append(f'{key}: missing {config["runtime"][key]}')
    for experiment in selected:
        if experiment['lora'] and not Path(experiment['lora']).is_file():
            problems.append(f'{experiment["id"]}: missing LoRA GGUF {experiment["lora"]}')
    for key in ('model_port', 'embedding_port'):
        if key not in config['runtime']:
            continue
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', config['runtime'][key]))
            except OSError:
                problems.append(f'{key} is occupied; choose another dedicated evaluation port')
    return problems


class ModelServer:
    def __init__(self, command, port, log):
        self.command, self.port, self.log = command, port, log
    def __enter__(self):
        self.stream = self.log.open('w', encoding='utf-8')
        self.process = subprocess.Popen(self.command, stdout=self.stream, stderr=subprocess.STDOUT,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.url = f'http://127.0.0.1:{self.port}'
        deadline = time.monotonic() + 90
        with httpx.Client(trust_env=False, timeout=2) as client:
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    break
                try:
                    if client.get(self.url + '/health').status_code == 200:
                        return self
                except httpx.HTTPError:
                    pass
                time.sleep(.2)
        self.__exit__(None, None, None)
        raise RuntimeError(f'Model startup failed; see {self.log}')
    def __exit__(self, *_):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.stream.close()


class Components:
    def __init__(self, experiment, model_url, embedding_url, output, seed, temperature=.1, max_output_tokens=512):
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
        from langchain_chroma import Chroma
        from langchain_core.documents import Document
        from app.agent.travel.services.document_ids import split_guide_documents
        from app.agent.utils.file_handler import txt_loader_by_city
        self.experiment, self.seed = experiment, seed
        self.model = ChatOpenAI(model='qwen', base_url=model_url + '/v1', api_key='local', temperature=temperature,
                                max_tokens=max_output_tokens, max_retries=0, timeout=45, http_async_client=httpx.AsyncClient(trust_env=False),
                                http_client=httpx.Client(trust_env=False))
        self.store = None
        self.slot_examples = []
        if experiment['rag']:
            source = BASE / 'app/agent/data/china_city_guide.txt'
            docs = split_guide_documents(txt_loader_by_city(str(source)), source)
            embeddings = OpenAIEmbeddings(model='m3e', base_url=embedding_url + '/v1', api_key='local', check_embedding_ctx_length=False, max_retries=0,
                                          http_client=httpx.Client(trust_env=False), timeout=30)
            self.store = Chroma(collection_name='eval-guide', embedding_function=embeddings, persist_directory=str(output / 'chroma'))
            self.store.add_documents(docs, ids=[d.metadata['chunk_id'] for d in docs])
            self.slot_examples = read_jsonl(BASE / 'app/agent/data/slot_example.jsonl')
            self.slot_store = Chroma(collection_name='eval-slots', embedding_function=embeddings, persist_directory=str(output / 'chroma'))
            self.slot_store.add_documents([Document(page_content=r['query'], metadata={'slots': r['slots']}) for r in self.slot_examples], ids=[f'slot-{i}' for i in range(len(self.slot_examples))])

    async def route(self, query):
        from app.agent.utils.prompt_loader import load_prompt
        tools = [{'type': 'function', 'function': {'name': name + '_tool', 'description': description, 'parameters': {'type': 'object', 'properties': {}}}} for name, description in [('travel_agent', '处理旅行规划、行程推荐、攻略'), ('operation_agent', '处理记账、点亮城市、查账单'), ('chat_agent', '处理闲聊、日常对话')]]
        message = await self.model.bind_tools(tools, tool_choice='required').ainvoke([('system', load_prompt('intent')), ('human', query)])
        return message.tool_calls[0]['name'].removesuffix('_tool') if message.tool_calls else None

    async def slots(self, query):
        from app.agent.travel.services.slot_filler import SlotFillerService
        service = SlotFillerService.__new__(SlotFillerService)
        docs = await asyncio.to_thread(self.slot_store.similarity_search, query, k=1) if self.store else []
        text = (await self.model.ainvoke(service._build_prompt(query, docs, structured=True))).content
        self.slot_outputs.append(text)
        return service._parse(text, query=query)

    async def plan(self, case, state):
        from evaluation.fixtures import planning_data
        from app.agent.travel.services.planner_engine import Planner, activity_cost
        begin = time.perf_counter()
        cons = await self.slots(case['query'])
        state.update(predicted_slots=cons, slot_latency_ms=(time.perf_counter() - begin) * 1000)
        if (any(cons[k] in (None, '?') for k in case['slots'])
                or cons['days'] > 7 or (cons['start_city'] == cons['target_city'] and cons['days'] > 1)):
            state.update(planning_success=False, tool_success=False)
            return '请补全旅行规划所需信息，或调整不支持的天数。'
        begin = time.perf_counter()
        data = planning_data(cons['start_city'], cons['target_city'], case['scenario'])
        state['fixture_latency_ms'] = (time.perf_counter() - begin) * 1000
        begin = time.perf_counter()
        random.seed(self.seed)
        planner = Planner(cons, data)
        ok, result = await asyncio.to_thread(planner.search)
        state['planner_latency_ms'] = (time.perf_counter() - begin) * 1000
        itinerary = result if isinstance(result, list) else result.get('itinerary', [])
        total = activity_cost(a for day in itinerary for a in day['activities'])
        state['plan'] = {'itinerary': itinerary, 'total_cost': total, 'nodes': planner.nodes}
        # Score against GOLD constraints, not possibly mis-extracted budget/days.
        gold = case['slots']
        conflict = has_time_conflict(itinerary)
        over = bool(itinerary) and total > gold['budget']
        feasible = bool(ok and itinerary)
        slots_match = all(cons.get(k) == value for k, value in gold.items())
        rides = [a for day in itinerary for a in day['activities'] if a['type'] in ('train', 'airplane', 'intercity')]
        start, target = gold['start_city'], gold['target_city']
        correct_transport = start == target or (
            len(rides) >= 2 and (rides[0].get('start'), rides[0].get('end')) == (start, target)
            and (rides[-1].get('start'), rides[-1].get('end')) == (target, start)
        )
        valid_plan = feasible and correct_transport and len(itinerary) == gold['days'] and not over and not conflict
        state.update(budget_overrun=over, time_conflict=conflict, tool_success=feasible,
                     planning_success=slots_match and (valid_plan if case['expected_feasible'] else not feasible))
        return json.dumps(state['plan'], ensure_ascii=False) if feasible else result['warning']

    async def rag(self, case, state):
        query = case['query']
        notice = live_data_notice(query)
        begin = time.perf_counter()
        hits = await asyncio.to_thread(self.store.similarity_search_with_score, query, k=5) if self.store and not notice else []
        state['retrieval_latency_ms'] = (time.perf_counter() - begin) * 1000
        state['raw_retrieved_ids'] = [d.metadata['doc_id'] for d, _ in hits]
        context_hits = filter_hits(hits)
        lines = evidence_lines(context_hits)
        state['retrieved_ids'] = list(dict.fromkeys(d.metadata['doc_id'] for d, _ in lines))
        answer = None
        citations = []
        if lines:
            begin = time.perf_counter()
            reply = await self.model.ainvoke(evidence_prompt(query, lines), response_format=EVIDENCE_RESPONSE_FORMAT, max_tokens=48)
            state['answer_latency_ms'] = (time.perf_counter() - begin) * 1000
            if parsed := parse_evidence_answer(reply.content, lines, query=query):
                answer, citations = parsed
        response = answer or notice or NO_EVIDENCE
        expected = case.get('answer')
        state.update(abstained=answer is None, answer=response, citations=citations,
                     answer_key_match=bool(answer and expected in answer) if expected and case['relevant_ids'] else None,
                     gold_quote_match=any(c['doc_id'] in case['relevant_ids'] and expected in c['quote']
                                          for c in citations) if expected and case['relevant_ids'] else None,
                     tool_success=bool(lines) if case['relevant_ids'] else None)
        return response

    async def execute(self, case):
        from app.agent.tracord_agent import TracordAgent
        from app.agent.results import failure
        from langchain_core.messages import AIMessage
        state = dict(id=case['id'], task=case['task'], tool_success=None, retried=False, latency_ms=0.0)
        if case['task'] == 'intent_slot':
            state.update(route_correct=False, expected_slots=case['slots'], predicted_slots={})
        elif case['task'] == 'plan':
            state.update(planning_success=False, budget_overrun=False, time_conflict=False)
        else:
            state.update(relevant_ids=case['relevant_ids'], retrieved_ids=[], abstained=False)
            if case['relevant_ids'] and case.get('answer'):
                state.update(answer_key_match=False, gold_quote_match=False)
        start = time.perf_counter()
        self.slot_outputs = []
        self.model.seed = self.seed
        try:
            if case['task'] == 'intent_slot':
                route = await self.route(case['query'])
                state.update(predicted_route=route, route_correct=route == case['intent'])
                if case['slots']:
                    state['predicted_slots'] = await self.slots(case['query'])
            else:
                owner = self
                class Child:
                    def __init__(self, kind): self.kind = kind
                    async def ainvoke(self, *_args, **_kwargs):
                        state['attempts'] = state.get('attempts', 0) + 1
                        state['retried'] = state['attempts'] > 1
                        if self.kind != 'travel':
                            return {'messages': [AIMessage(content=failure('unsupported_eval_route', 'non-travel route'))]}
                        result = await (owner.plan(case, state) if case['task'] == 'plan' else owner.rag(case, state))
                        return {'messages': [AIMessage(content=result or failure('component_failed', 'no valid output'))]}
                agent = TracordAgent(None, None, None, 1, model=self.model, harness=self.experiment['harness'],
                                      children={key: Child(key) for key in ('travel', 'operation', 'chat')})
                state['response'] = ''.join([part async for part in agent.execute_stream(case['query'])])
        except Exception as error:
            state['error'] = f'{type(error).__name__}: {error}'
            if case['task'] != 'intent_slot':
                state['tool_success'] = False
        state['latency_ms'] = round((time.perf_counter() - start) * 1000, 3)
        # No-answer RAG is scored by abstention, including failed/exception paths.
        # Excluding it here also covers failures before rag() is invoked.
        if case['task'] == 'rag' and not case['relevant_ids']:
            state['tool_success'] = None
        if self.slot_outputs:
            state['raw_slot_outputs'] = self.slot_outputs
        return state


def aggregate(repeats):
    keys = [k for k, value in repeats[0].items() if isinstance(value, (float, int)) and k != 'samples']
    return {key: {'mean': mean(values), 'std': stdev(values) if len(values) > 1 else 0, 'n': len(values)} for key in keys if (values := [r[key] for r in repeats if r[key] is not None])}


async def run(args):
    if args.limit is not None and args.limit <= 0:
        raise ValueError('--limit must be positive')
    if args.repeats is not None and args.repeats <= 0:
        raise ValueError('--repeats must be positive')
    config = yaml.safe_load(args.config.read_text(encoding='utf-8'))
    config['protocol'].setdefault('max_output_tokens', 512)
    if config['protocol']['max_output_tokens'] <= 0:
        raise ValueError('protocol.max_output_tokens must be positive')
    if config['protocol']['repeats'] <= 0:
        raise ValueError('protocol.repeats must be positive')
    if config['protocol']['concurrency'] != 1:
        raise ValueError('Only concurrency=1 is supported by the reproducible protocol')
    selected = [e for e in config['experiments'] if not args.only or e['id'] in args.only]
    if not selected or (args.only and set(args.only) - {e['id'] for e in selected}):
        raise ValueError('Unknown experiment selection')
    cases, dataset_manifest = validate_dataset(BASE / config['protocol']['dataset'])
    if args.validate_only:
        print(f'Dataset validated: {len(cases)} cases')
        return True
    resolve_runtime_paths(config)
    problems = preflight(config, selected)
    if args.preflight:
        print(json.dumps({'experiments': selected, 'cases': len(cases), 'problems': problems}, ensure_ascii=False, indent=2))
        return not problems
    if problems:
        raise ValueError('\n'.join(problems))
    if args.diagnostic_rag:
        if len(selected) != 1 or selected[0]['id'] != 'base':
            raise ValueError('--diagnostic-rag requires --only base')
        selected = [dict(selected[0], id='base_rag_diagnostic', rag=True, harness=True)]
    if args.limit:
        cases = [r for task in ('intent_slot', 'plan', 'rag') for r in [c for c in cases if c['task'] == task][:args.limit]]
    case_ids = set(getattr(args, 'case_id', None) or ())
    if case_ids:
        if missing := case_ids - {case['id'] for case in cases}:
            raise ValueError(f"Unknown or excluded case IDs: {', '.join(sorted(missing))}")
        cases = [case for case in cases if case['id'] in case_ids]
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    runtime = config['runtime']
    hashes = {key: fingerprint(runtime[key]) for key in ('server', 'base_model', 'embedding_model')}
    manifest = {'protocol': 'controlled-components-v3', 'smoke': bool(args.limit or case_ids), 'config': config, 'dataset': dataset_manifest, 'runtime_hashes': hashes, 'platform': platform.platform(), 'python': platform.python_version(), 'packages': {k: importlib.metadata.version(k) for k in ('langchain', 'langchain-openai', 'chromadb', 'pandas')}, 'prompts': {p.name: fingerprint(p) for p in (BASE / 'app/agent/prompts').glob('*.txt')}}
    manifest['case_ids'] = [case['id'] for case in cases]
    manifest['diagnostic_rag'] = args.diagnostic_rag
    manifest['executed_experiments'] = selected
    manifest['rag_metric_protocol'] = 'bounded-chunks-and-verified-quotes-v3'
    manifest['source_hashes'] = {name: fingerprint(BASE / name) for name in ('evaluation/execute.py', 'evaluation/metrics.py', 'evaluation/fixtures.py', 'app/agent/tracord_agent.py', 'app/agent/travel/services/slot_filler.py', 'app/agent/travel/services/planner_engine.py', 'app/agent/travel/services/document_ids.py', 'app/agent/travel/services/rag_evidence.py')}
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    summaries = {}
    emb_command = [runtime['server'], '-m', runtime['embedding_model'], '--host', '127.0.0.1', '--port', str(runtime['embedding_port']), '--alias', 'm3e', '--embedding', '--pooling', 'mean', '--parallel', '1', '-b', '512', '-ub', '512']
    with ModelServer(emb_command, runtime['embedding_port'], output / 'embedding.log') as embeddings:
        for experiment in selected:
            exp_dir = output / experiment['id']
            exp_dir.mkdir()
            command = [runtime['server'], '-m', runtime['base_model'], '--host', '127.0.0.1', '--port', str(runtime['model_port']), '--alias', 'qwen', '--parallel', '1', '-c', '8192', '--reasoning', 'off', '--seed', str(config['protocol']['seed'])]
            if experiment['lora']:
                command += ['--lora', experiment['lora']]
                (exp_dir / 'lora.sha256').write_text(fingerprint(experiment['lora']), encoding='utf-8')
            with ModelServer(command, runtime['model_port'], exp_dir / 'model.log') as server:
                adapter = Components(experiment, server.url, embeddings.url, exp_dir, config['protocol']['seed'], config['protocol']['temperature'], config['protocol']['max_output_tokens'])
                reports = []
                for repeat in range(args.repeats or config['protocol']['repeats']):
                    results = []
                    with (exp_dir / f'repeat-{repeat+1}.jsonl').open('w', encoding='utf-8') as stream:
                        for i, case in enumerate(cases):
                            adapter.seed = config['protocol']['seed'] + repeat
                            row = await adapter.execute(case)
                            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
                            stream.flush()
                            results.append(row)
                            print(f'{experiment["id"]} repeat={repeat+1} {i+1}/{len(cases)} {case["id"]}', flush=True)
                    report = summarize(results)
                    reports.append(report)
                    (exp_dir / f'repeat-{repeat+1}.metrics.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
                summaries[experiment['id']] = aggregate(reports)
    (output / 'summary.json').write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding='utf-8')
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=BASE / 'evaluation/ablations.yml')
    parser.add_argument('--output', type=Path, default=BASE / 'evaluation/results' / time.strftime('%Y%m%d-%H%M%S'))
    parser.add_argument('--only', nargs='+')
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--validate-only', action='store_true')
    parser.add_argument('--diagnostic-rag', action='store_true', help='Base model + RAG + harness diagnostic, not a LoRA ablation')
    parser.add_argument('--limit', type=int, help='Smoke test: number of cases per task')
    parser.add_argument('--case-id', nargs='+', help='Smoke test: run only the named cases from the frozen set')
    parser.add_argument('--repeats', type=int)
    args = parser.parse_args()
    raise SystemExit(0 if asyncio.run(run(args)) else 2)


if __name__ == '__main__':
    main()
