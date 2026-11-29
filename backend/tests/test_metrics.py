from evaluation.metrics import has_time_conflict, recall_at_k, slot_scores, summarize


def test_slot_f1_counts_equal_numeric_values_as_matches():
    assert slot_scores({"budget": 1200}, {"budget": 1200.0}) == (1.0, 1.0, 1.0)


def test_slot_exact_and_f1():
    slots = {"start_city": "北京", "target_city": "杭州", "days": 3, "budget": 4000, "people_number": 1}
    assert slot_scores(slots, slots)[:2] == (1.0, 1.0)


def test_rag_recall_at_5():
    assert recall_at_k(["a", "b"], ["x", "a", "y", "z", "b", "c"]) == 1.0


def test_time_conflict_detection():
    itinerary = [{"activities": [{"start_time": "09:00", "end_time": "10:30"}, {"start_time": "10:00", "end_time": "11:00"}]}]
    assert has_time_conflict(itinerary)


def test_summary_latency_percentiles():
    result = summarize([{'task': 'intent_slot', 'latency_ms': x, 'route_correct': True, 'expected_slots': {}, 'predicted_slots': {}, 'retried': False, 'tool_success': None} for x in [10, 20, 30, 40]])
    assert result["latency_p50_ms"] == 25
    assert result["latency_p95_ms"] > 30


def test_mixed_tasks_do_not_dilute_route_accuracy():
    rows = [dict(task='intent_slot', route_correct=True, expected_slots={}, predicted_slots={}), dict(task='plan', planning_success=False, budget_overrun=False, time_conflict=False), dict(task='rag', relevant_ids=['a'], retrieved_ids=['a'], abstained=False)]
    rows = [dict(row, latency_ms=10, tool_success=None, retried=False) for row in rows]
    assert summarize(rows)['route_accuracy'] == 1
    assert summarize(rows)['denominators']['routes'] == 1


def test_missing_metric_fields_are_not_silently_zero():
    import pytest
    with pytest.raises(ValueError, match='Missing fields'):
        summarize([dict(task='plan', latency_ms=10)])


def test_no_answer_and_empty_tasks_are_not_false_zeroes():
    assert recall_at_k([], []) is None
    assert summarize([])['planning_success_rate'] is None


def test_transport_and_overnight_conflicts():
    assert has_time_conflict([{'activities': [{'start_time': '23:00', 'end_time': '01:00'}]}])
    assert has_time_conflict([{'activities': [{'start_time': '09:00', 'end_time': '10:00', 'transports': [{'start_time': '09:30', 'end_time': '09:45'}]}]}])
