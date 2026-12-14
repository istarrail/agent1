from __future__ import annotations

from statistics import median
import math


SLOTS = ("start_city", "target_city", "days", "budget", "people_number")


def percentile(values: list[float], q: float) -> float:
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def slot_scores(expected: dict, predicted: dict) -> tuple[float, float, float]:
    if not expected:
        raise ValueError('No annotated slots')
    supplied = expected.keys() & predicted.keys()
    # Compare typed values consistently for exact match and F1 (e.g. 1200 == 1200.0).
    tp = sum(expected[k] == predicted[k] for k in supplied)
    exact = float(tp == len(expected))
    precision = tp / max(1, len(supplied))
    recall = tp / len(expected)
    f1 = 2 * precision * recall / max(1e-12, precision + recall)
    return exact, f1, recall


def recall_at_k(expected_ids: list[str], retrieved_ids: list[str], k: int = 5) -> float:
    wanted = set(expected_ids)
    return len(wanted & set(list(dict.fromkeys(retrieved_ids))[:k])) / len(wanted) if wanted else None


def has_time_conflict(itinerary: list[dict]) -> bool:
    def minutes(value: str) -> int:
        h, m = map(int, value.split(":"))
        if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m):
            raise ValueError('Invalid time')
        return h * 60 + m
    for day in itinerary:
        spans = []
        for activity in day.get("activities", []):
            for event in [*activity.get('transports', []), activity]:
                try:
                    start, end = minutes(event['start_time']), minutes(event['end_time'])
                except (KeyError, TypeError, ValueError):
                    return True
                if end < start:
                    return True
                spans.append((start, end))
        spans.sort()
        if any(end > next_start for (_, end), (next_start, _) in zip(spans, spans[1:])):
            return True
    return False


def summarize(records: list[dict]) -> dict:
    n = max(1, len(records))
    def mean(rows, key):
        return sum(float(r[key]) for r in rows) / len(rows) if rows else None
    required = {'intent_slot': {'route_correct', 'expected_slots', 'predicted_slots'}, 'plan': {'planning_success', 'budget_overrun', 'time_conflict'}, 'rag': {'relevant_ids', 'retrieved_ids', 'abstained'}}
    for record in records:
        task = record.get('task')
        if task not in required:
            raise ValueError(f'Unknown task: {task}')
        missing = (required[task] | {'latency_ms', 'tool_success', 'retried'}) - record.keys()
        if missing:
            raise ValueError(f'Missing fields for {task}: {sorted(missing)}')
        if not isinstance(record['latency_ms'], (float, int)) or not math.isfinite(record['latency_ms']) or record['latency_ms'] < 0:
            raise ValueError('latency_ms must be finite and nonnegative')
        for field in ['retried', 'tool_success', *({'intent_slot': ['route_correct'], 'plan': ['planning_success', 'budget_overrun', 'time_conflict'], 'rag': ['abstained']}[task])]:
            if type(record[field]) is not bool and not (field == 'tool_success' and record[field] is None):
                raise ValueError(f'{field} must be bool; tool_success may be null')
    latencies = [float(r.get("latency_ms", 0)) for r in records]
    plans = [r for r in records if r.get("task") == "plan"]
    rags = [r for r in records if r.get("task") == "rag"]
    slots = [r for r in records if r.get("task") == "intent_slot"]
    slot_values = [slot_scores(r['expected_slots'], r['predicted_slots']) for r in slots if r['expected_slots']]
    tools = [r for r in records if r['tool_success'] is not None]
    answerable = [r for r in rags if r['relevant_ids']]
    no_answer = [r for r in rags if not r['relevant_ids']]
    answer_key = [r for r in answerable if r.get('answer_key_match') is not None]
    gold_quote = [r for r in answerable if r.get('gold_quote_match') is not None]
    return {
        "samples": len(records),
        "denominators": {'routes': len(slots), 'slots': len(slot_values), 'tools': len(tools), 'plans': len(plans), 'rag_answerable': len(answerable), 'rag_no_answer': len(no_answer), 'retries': len(records)},
        "route_accuracy": mean(slots, 'route_correct'),
        "slot_exact_match": sum(x[0] for x in slot_values) / len(slot_values) if slot_values else None,
        "slot_f1": sum(x[1] for x in slot_values) / len(slot_values) if slot_values else None,
        "tool_success_rate": mean(tools, 'tool_success'),
        "planning_success_rate": mean(plans, 'planning_success'),
        "budget_overrun_rate": mean(plans, 'budget_overrun'),
        "time_conflict_rate": mean(plans, 'time_conflict'),
        "retry_rate": mean(records, 'retried'),
        "latency_p50_ms": median(latencies) if latencies else None,
        "latency_by_task": {task: {'p50_ms': percentile([r['latency_ms'] for r in records if r['task'] == task], .5), 'p95_ms': percentile([r['latency_ms'] for r in records if r['task'] == task], .95)} for task in required},
        "latency_p95_ms": percentile(latencies, .95),
        "rag_recall_at_5": sum(recall_at_k(r['relevant_ids'], r['retrieved_ids']) for r in answerable) / len(answerable) if answerable else None,
        "rag_no_answer_accuracy": mean(no_answer, 'abstained'),
        "rag_answer_key_match_rate": mean(answer_key, 'answer_key_match'),
        "rag_gold_quote_match_rate": mean(gold_quote, 'gold_quote_match'),
    }
