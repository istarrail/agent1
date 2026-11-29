from copy import deepcopy
import json
import pytest
from evaluation.report_results import extra_metrics, collect, audit
from evaluation.execute import validate_dataset, BASE


def test_strict_plan_rejects_wrong_city_and_parser_failure():
    slots = dict(start_city='北京', target_city='杭州', days=1, budget=1000, people_number=1)
    case = dict(id='p', slots=slots, expected_feasible=True)
    activities = [dict(type='train', start='北京', end='杭州', cost=100, start_time='08:00', end_time='10:00'),
                  dict(type='train', start='杭州', end='北京', cost=100, start_time='20:00', end_time='22:00')]
    row = dict(id='p', task='plan', predicted_slots=slots, latency_ms=10, budget_overrun=False,
               plan={'itinerary': [{'day': 1, 'activities': activities}]})
    assert extra_metrics([row], {'p': case})['strict_planning_success'] == 1
    wrong = deepcopy(row)
    wrong['plan']['itinerary'][0]['activities'][0]['end'] = '上海'
    assert extra_metrics([wrong], {'p': case})['strict_planning_success'] == 0
    empty = dict(id='p', task='plan', predicted_slots={}, latency_ms=10)
    assert extra_metrics([empty], {'p': dict(case, expected_feasible=False)})['strict_planning_success'] == 0
    empty.update(predicted_slots=slots, plan={'itinerary': []})
    assert extra_metrics([empty], {'p': dict(case, expected_feasible=False)})['strict_planning_success'] == 1


def test_report_rejects_incomplete_runs(tmp_path):
    _, dataset = validate_dataset(BASE / 'evaluation/datasets/v2')
    manifest = dict(smoke=False, dataset=dataset, rag_metric_protocol='threshold-filtered-recall-no-answer-excluded-v1',
                    executed_experiments=[{'id': 'base'}], config={'protocol': {'repeats': 3}})
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    (tmp_path / 'base').mkdir()
    with pytest.raises(ValueError, match='Missing repeats'):
        collect(tmp_path)
    for i in range(3):
        (tmp_path / 'base' / f'repeat-{i+1}.jsonl').write_text('{}\n', encoding='utf-8')
    with pytest.raises(KeyError):
        collect(tmp_path)


def test_data_audit_preserves_human_annotations(tmp_path):
    path = tmp_path / 'human_review_sample.jsonl'
    path.write_text('reviewer-owned-content', encoding='utf-8')
    result = audit(tmp_path)
    assert path.read_text(encoding='utf-8') == 'reviewer-owned-content'
    assert result['exact_matches'] == []
    assert result['unique_pool_counts']['training'] == 201
    assert len(result['cross_task_duplicate_records']) == 60


def test_report_accepts_three_complete_repeats(tmp_path):
    cases, dataset = validate_dataset(BASE / 'evaluation/datasets/v2')
    manifest = dict(smoke=False, dataset=dataset, rag_metric_protocol='threshold-filtered-recall-no-answer-excluded-v1',
                    executed_experiments=[{'id': 'base'}], config={'protocol': {'repeats': 3}})
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    (tmp_path / 'base').mkdir()
    rows = []
    for case in cases:
        row = dict(id=case['id'], task=case['task'], latency_ms=10, tool_success=None, retried=False)
        if case['task'] == 'intent_slot':
            row.update(route_correct=True, expected_slots=case['slots'], predicted_slots=case['slots'])
        elif case['task'] == 'plan':
            row.update(planning_success=False, budget_overrun=False, time_conflict=False)
        else:
            row.update(relevant_ids=case['relevant_ids'], retrieved_ids=[], abstained=True)
        rows.append(row)
    for i in range(3):
        (tmp_path / 'base' / f'repeat-{i+1}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
    _, experiments = collect(tmp_path)
    assert len(experiments['base']) == 3
    assert experiments['base'][0]['route_accuracy'] == 1
    assert experiments['base'][0]['strict_planning_success'] == 0
    assert experiments['base'][0]['budget_satisfaction_given_plan'] is None
