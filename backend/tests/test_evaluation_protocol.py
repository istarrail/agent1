import pytest
from evaluation.build_v2 import intent_cases, plan_cases, rag_cases, SOURCE
from evaluation.execute import aggregate, validate_dataset, BASE, preflight
from app.agent.travel.services.document_ids import identify_documents
from langchain_core.documents import Document


def test_dataset_unique_and_annotations_resolve_to_real_corpus():
    for cases, expected in [(intent_cases(), 150), (plan_cases(), 40), (rag_cases(), 50)]:
        assert len(cases) == len({c['query'] for c in cases}) == expected
    docs = identify_documents([Document(page_content=p.strip()) for p in SOURCE.read_text(encoding='utf-8').split('###') if p.strip()], SOURCE)
    by_id = {d.metadata['doc_id']: d.page_content for d in docs}
    for case in rag_cases():
        for identity in case['relevant_ids']:
            assert identity in by_id
            assert case['answer'] in by_id[identity]
    cases, _ = validate_dataset(BASE / 'evaluation/datasets/v2')
    assert len(cases) == 240


def test_aggregate_mean_and_std():
    assert aggregate([{'route_accuracy': .5}, {'route_accuracy': 1.0}])['route_accuracy']['mean'] == .75


def test_missing_lora_is_explicit(tmp_path):
    config = {'runtime': {key: __file__ for key in ('server', 'base_model', 'embedding_model')}}
    errors = preflight(config, [{'id': 'lora', 'lora': str(tmp_path / 'missing.gguf')}])
    assert len(errors) == 1 and 'LoRA' in errors[0]


async def test_four_experiments_three_repeats_produce_files(monkeypatch, tmp_path):
    import argparse
    import json
    import yaml
    from evaluation import execute
    runtime_file = tmp_path / 'model.gguf'
    runtime_file.write_text('test-only', encoding='utf-8')
    config = {'runtime': {key: str(runtime_file) for key in ('server', 'base_model', 'embedding_model')}, 'protocol': {'dataset': 'evaluation/datasets/v2', 'repeats': 3, 'seed': 42, 'concurrency': 1, 'temperature': .1}, 'experiments': [dict(id=name, lora=None if i == 0 else str(runtime_file), rag=i >= 2, harness=i == 3) for i, name in enumerate(['base', 'lora', 'lora_rag', 'lora_rag_harness'])]}
    config['runtime'].update(model_port=18080, embedding_port=18081)
    config_path = tmp_path / 'config.yml'
    config_path.write_text(yaml.safe_dump(config), encoding='utf-8')
    calls = []
    class Server:
        def __init__(self, *args): self.url = 'http://test'
        def __enter__(self): return self
        def __exit__(self, *_): pass
    class Adapter:
        def __init__(self, experiment, *args): self.experiment = experiment
        async def execute(self, case):
            calls.append((self.experiment['id'], case['id']))
            row = dict(task=case['task'], id=case['id'], latency_ms=10, retried=False, tool_success=None)
            if case['task'] == 'intent_slot': row.update(route_correct=True, expected_slots=case['slots'], predicted_slots=case['slots'])
            if case['task'] == 'plan': row.update(planning_success=True, budget_overrun=False, time_conflict=False)
            if case['task'] == 'rag': row.update(relevant_ids=case['relevant_ids'], retrieved_ids=case['relevant_ids'], abstained=False)
            return row
    monkeypatch.setattr(execute, 'ModelServer', Server)
    monkeypatch.setattr(execute, 'Components', Adapter)
    monkeypatch.setattr(execute, 'preflight', lambda *_: [])
    output = tmp_path / 'results'
    args = argparse.Namespace(config=config_path, only=None, validate_only=False, preflight=False, diagnostic_rag=False, limit=1, repeats=None, output=output)
    assert await execute.run(args)
    assert len(calls) == 4 * 3 * 3
    assert len(list(output.glob('*/repeat-*.jsonl'))) == 12
    summary = json.loads((output / 'summary.json').read_text())
    assert len(summary) == 4
    assert summary['base']['route_accuracy']['n'] == 3


@pytest.mark.parametrize('relevant_ids,abstained', [(['gold'], False), ([], True), ([], False)])
async def test_rag_recall_uses_only_context_and_no_answer_excludes_tools(relevant_ids, abstained):
    import json
    from types import SimpleNamespace
    from evaluation.execute import Components
    from evaluation.metrics import summarize

    prompts = []
    hits = [(Document(page_content=text, metadata={
        'doc_id': identity, 'chunk_id': identity + '-chunk', 'source': 'guide.txt',
    }), score)
            for identity, text, score in [('accepted', 'allowed context', .2),
                                          ('gold', 'filtered gold context', .680001),
                                          ('boundary', 'boundary context', .68)]]
    class Store:
        def similarity_search_with_score(self, query, k):
            assert k == 5
            return hits
    class Model:
        async def ainvoke(self, prompt, **_):
            prompts.append(prompt)
            return SimpleNamespace(content=json.dumps({'line': 0 if abstained else 1}))
    adapter = Components.__new__(Components)
    adapter.store, adapter.model = Store(), Model()
    state = dict(task='rag', relevant_ids=relevant_ids, latency_ms=1, retried=False)
    await adapter.rag({'query': 'question', 'relevant_ids': relevant_ids}, state)
    assert state['raw_retrieved_ids'] == ['accepted', 'gold', 'boundary']
    assert state['retrieved_ids'] == ['accepted', 'boundary']
    assert 'allowed context' in prompts[0] and 'boundary context' in prompts[0]
    assert 'filtered gold context' not in prompts[0]
    report = summarize([state])
    if relevant_ids:
        assert report['rag_recall_at_5'] == 0
        assert state['tool_success'] is True
    else:
        assert state['tool_success'] is None
        assert report['tool_success_rate'] is None
        assert report['denominators']['tools'] == 0
        assert report['rag_no_answer_accuracy'] == float(abstained)


async def test_empty_context_correct_abstention_does_not_lower_tool_rate():
    from types import SimpleNamespace
    from evaluation.execute import Components
    from evaluation.metrics import summarize
    class Model:
        async def ainvoke(self, prompt):
            return SimpleNamespace(content='{"answerable": false, "answer": "资料无答案"}')
    adapter = Components.__new__(Components)
    adapter.store, adapter.model = None, Model()
    row = dict(task='rag', relevant_ids=[], latency_ms=1, retried=False)
    await adapter.rag({'query': 'question', 'relevant_ids': []}, row)
    assert row['retrieved_ids'] == row['raw_retrieved_ids'] == []
    assert row['tool_success'] is None
    plan = dict(task='plan', latency_ms=1, retried=False, tool_success=True,
                planning_success=True, budget_overrun=False, time_conflict=False)
    report = summarize([plan, row])
    assert report['tool_success_rate'] == 1
    assert report['denominators']['tools'] == 1
    assert report['rag_no_answer_accuracy'] == 1


@pytest.mark.parametrize('relevant_ids,expected', [([], None), (['gold'], False)])
async def test_rag_execution_exception_preserves_tool_denominator(monkeypatch, relevant_ids, expected):
    from types import SimpleNamespace
    from evaluation.execute import Components
    from app.agent import tracord_agent
    def fail(*args, **kwargs):
        raise RuntimeError('model unavailable')
    monkeypatch.setattr(tracord_agent, 'TracordAgent', fail)
    adapter = Components.__new__(Components)
    adapter.model, adapter.seed, adapter.experiment = SimpleNamespace(), 42, {'harness': True}
    row = await adapter.execute({'task': 'rag', 'id': 'test', 'query': 'q', 'relevant_ids': relevant_ids})
    assert row['tool_success'] is expected
    assert row['abstained'] is False
    assert 'model unavailable' in row['error']
