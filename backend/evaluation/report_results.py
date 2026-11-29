"""Audit data separation and report complete real runs without inventing scores.

python -m evaluation.report_results --audit-only --output evaluation/reports/20261118
python -m evaluation.report_results --runs evaluation/results/RUN1 evaluation/results/RUN2 --output evaluation/reports/20261118
"""
import argparse
from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
from statistics import mean, stdev
import unicodedata

from evaluation.execute import BASE, validate_dataset
from evaluation.metrics import has_time_conflict, summarize
from evaluation.run import read_jsonl


def normalize(text):
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]', '', unicodedata.normalize('NFKC', text).lower())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(output):
    cases, manifest = validate_dataset(BASE / 'evaluation/datasets/v2')
    training = BASE / 'train_data/tool_calling_train.jsonl'
    examples = BASE / 'app/agent/data/slot_example.jsonl'
    pools = {'training': [m['value'] for row in read_jsonl(training) for m in row['messages'] if m['from'] == 'human'],
             'slot_examples': [r['query'] for r in read_jsonl(examples)]}
    normalized = {key: {normalize(q) for q in queries} for key, queries in pools.items()}
    exact, candidates = [], []
    for case in cases:
        query = normalize(case['query'])
        for pool, queries in pools.items():
            if query in normalized[pool]:
                exact.append({'id': case['id'], 'pool': pool, 'query': case['query']})
            closest = max(queries, key=lambda q: SequenceMatcher(None, query, normalize(q)).ratio())
            similarity = SequenceMatcher(None, query, normalize(closest)).ratio()
            if similarity >= .65:
                candidates.append({'id': case['id'], 'query': case['query'], 'pool': pool,
                                   'candidate': closest, 'character_similarity': similarity,
                                   'status': 'pending_human_semantic_review'})
    counts = Counter(normalize(c['query']) for c in cases)
    cross_task = [{'query': c['query'], 'id': c['id']} for c in cases if counts[normalize(c['query'])] > 1]
    report = {'dataset': manifest, 'pool_counts': {k: len(v) for k, v in pools.items()},
              'unique_pool_counts': {k: len(v) for k, v in normalized.items()},
              'source_sha256': {str(p.relative_to(BASE)): sha(p) for p in (training, examples)},
              'normalization': 'NFKC + lowercase + letters/digits/CJK only',
              'exact_matches': exact, 'near_match_candidates': candidates,
              'cross_task_duplicate_records': cross_task,
              'human_review': 'not_completed', 'tuning_history': 'unknown',
              'limitation': 'No exact matches does not establish semantic or historical tuning isolation; base pretraining data unknown.'}
    (output / 'data_audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    rng = random.Random(20261118)
    # Include difficult intent cases, infeasible plans and no-answer RAG explicitly.
    buckets = [([c for c in cases if c['task'] == 'intent_slot' and c['slots'] and 'complete' not in c.get('tags', [])], 5),
               ([c for c in cases if c['task'] == 'intent_slot' and 'complete' in c.get('tags', [])], 3),
               ([c for c in cases if c['task'] == 'intent_slot' and not c['slots']], 4),
               ([c for c in cases if c['task'] == 'plan' and c['expected_feasible']], 4),
               ([c for c in cases if c['task'] == 'plan' and not c['expected_feasible']], 4),
               ([c for c in cases if c['task'] == 'rag' and c['relevant_ids']], 6),
               ([c for c in cases if c['task'] == 'rag' and not c['relevant_ids']], 4)]
    sampled = [dict(c, human_review_status='pending', reviewer=None, notes='') for pool, n in buckets for c in rng.sample(pool, n)]
    worksheet = output / 'human_review_sample.jsonl'
    # Never overwrite human annotations on a subsequent report generation.
    if not worksheet.exists():
        worksheet.write_text(''.join(json.dumps(c, ensure_ascii=False) + '\n' for c in sampled), encoding='utf-8')
    return report


def extra_metrics(rows, cases):
    plans = [r for r in rows if r['task'] == 'plan']
    generated = [r for r in plans if r.get('plan', {}).get('itinerary')]
    def fraction(count, total):
        return count / total if total else None
    def constraints_ok(row):
        gold = cases[row['id']]['slots']
        predicted = row.get('predicted_slots', {})
        return all(predicted.get(k) == gold[k] for k in gold)
    def valid_plan(row):
        gold = cases[row['id']]['slots']
        itinerary = row.get('plan', {}).get('itinerary', [])
        trains = [a for day in itinerary for a in day['activities'] if a['type'] in ('train', 'airplane')]
        correct_cities = (len(trains) >= 2 and trains[0].get('start') == gold['start_city']
                          and trains[0].get('end') == gold['target_city']
                          and trains[-1].get('start') == gold['target_city']
                          and trains[-1].get('end') == gold['start_city'])
        cost = sum(a.get('cost', 0) + sum(t.get('cost', 0) for t in a.get('transports', []))
                   for day in itinerary for a in day['activities'])
        return bool(itinerary and correct_cities and len(itinerary) == gold['days']
                    and constraints_ok(row) and cost <= gold['budget'] and not has_time_conflict(itinerary))
    # Stronger than legacy planning_success: full slot agreement + gold endpoints.
    strict_success = sum(valid_plan(r) if cases[r['id']]['expected_feasible']
                         else (constraints_ok(r) and 'plan' in r and not r['plan'].get('itinerary'))
                         for r in plans)
    return {'latency_mean_ms': mean(r['latency_ms'] for r in rows),
            'generated_plans': len(generated), 'plan_cases': len(plans),
            'budget_satisfaction_given_plan': fraction(sum(not r['budget_overrun'] for r in generated), len(generated)),
            'time_satisfaction_given_plan': fraction(sum(not has_time_conflict(r['plan']['itinerary']) for r in generated), len(generated)),
            'strict_planning_success': fraction(strict_success, len(plans)),
            'explicit_errors': sum('error' in r for r in rows)}


def collect(run):
    manifest = json.loads((run / 'manifest.json').read_text(encoding='utf-8'))
    if manifest['smoke'] or manifest.get('rag_metric_protocol') != 'threshold-filtered-recall-no-answer-excluded-v1':
        raise ValueError('Requires full run with corrected RAG metrics')
    cases, current = validate_dataset(BASE / 'evaluation/datasets/v2')
    if manifest['dataset'] != current:
        raise ValueError('Run dataset differs from current verified gold')
    by_id = {r['id']: r for r in cases}
    experiments = {}
    for experiment in manifest['executed_experiments']:
        repeats = []
        paths = sorted((run / experiment['id']).glob('repeat-*.jsonl'))
        if len(paths) != manifest['config']['protocol']['repeats']:
            raise ValueError('Missing repeats; no partial-run report allowed')
        for path in paths:
            rows = read_jsonl(path)
            if Counter(r['id'] for r in rows) != Counter(by_id.keys()):
                raise ValueError(f'Incomplete/duplicate predictions: {path}')
            repeats.append(dict(summarize(rows), **extra_metrics(rows, by_id)))
        experiments[experiment['id']] = repeats
    return manifest, experiments


def make_report(runs, output):
    output.mkdir(parents=True, exist_ok=True)
    data_audit = audit(output)
    all_results, manifests = {}, {}
    confusion, failure_examples, evidence = {}, [], []
    for run in runs:
        manifest, result = collect(run)
        if manifests:
            reference = next(iter(manifests.values()))
            for key in ('runtime_hashes', 'source_hashes', 'prompts', 'packages', 'platform'):
                if manifest.get(key) != reference.get(key):
                    raise ValueError(f'Incomparable runs: {key} differs')
            if manifest['config']['protocol'] != reference['config']['protocol']:
                raise ValueError('Incomparable runs: inference/data protocol differs')
        if set(result) & set(all_results):
            raise ValueError('Duplicate experiment IDs')
        all_results.update(result)
        manifests[str(run)] = manifest
        for experiment in result:
            confusion[experiment] = []
            for path in sorted((run / experiment).glob('repeat-*.jsonl')):
                rows = read_jsonl(path)
                cases, _ = validate_dataset(BASE / 'evaluation/datasets/v2')
                gold = {c['id']: c for c in cases}
                counts = Counter((gold[r['id']]['intent'], r.get('predicted_route', 'missing'))
                                 for r in rows if r['task'] == 'intent_slot')
                confusion[experiment].append([{'expected': a, 'predicted': b, 'count': n} for (a, b), n in counts.items()])
                destination = output / 'predictions' / experiment / path.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
                evidence.append({'path': str(destination.relative_to(output)), 'sha256': sha(destination)})
                if path.name == 'repeat-1.jsonl':
                    categories = {'route': lambda r: r['task'] == 'intent_slot' and not r['route_correct'],
                                  'slots': lambda r: r['task'] == 'intent_slot' and bool(r['expected_slots']) and any(r['predicted_slots'].get(k) != v for k, v in r['expected_slots'].items()),
                                  'plan': lambda r: r['task'] == 'plan' and not r['planning_success'],
                                  'rag_miss': lambda r: r['task'] == 'rag' and bool(r['relevant_ids']) and not set(r['relevant_ids']) & set(r['retrieved_ids']),
                                  'wrong_abstention': lambda r: r['task'] == 'rag' and not r['relevant_ids'] and not r['abstained']}
                    for category, predicate in categories.items():
                        failure_examples.extend({'experiment': experiment, 'category': category, 'gold': gold[r['id']], 'prediction': r}
                                                for r in [r for r in rows if predicate(r)][:3])
    payload = {'data_audit': data_audit, 'runs': manifests, 'per_repeat': all_results}
    payload.update(confusion_matrices=confusion, prediction_files=evidence)
    (output / 'measured_results.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'failure_examples.json').write_text(json.dumps(failure_examples, ensure_ascii=False, indent=2), encoding='utf-8')
    keys = [('route_accuracy', '意图路由准确率', True), ('slot_exact_match', '槽位整条 Exact Match', True),
            ('slot_f1', '槽位字段 F1', True), ('strict_planning_success', '严格规划成功率', True),
            ('generated_plans', '每轮实际生成行程数', False),
            ('budget_satisfaction_given_plan', '已生成行程预算满足率', True),
            ('time_satisfaction_given_plan', '已生成行程无时间冲突率', True),
            ('rag_recall_at_5', '阈值过滤后 Recall@5', True),
            ('rag_no_answer_accuracy', 'RAG组件无答案拒答率', True),
            ('latency_mean_ms', '平均请求延迟 ms', False), ('latency_p95_ms', 'P95 请求延迟 ms', False),
            ('retry_rate', '请求重试率', True)]
    names = list(all_results)
    text = ['# 实际效果评测（2026-11-18）', '',
            '以下结果来自本地真实模型、真实 m3e/Chroma 和 Planner.search 的受控组件运行。'
            '每组固定 240 条、3 轮，表中为三轮均值 ± 样本标准差；不是 720 条独立问题。'
            'base_rag_diagnostic 是基础模型+RAG+harness，两个因素同时变化，不能归因于单一机制；没有 LoRA 结果。', '',
            '| 指标 | ' + ' | '.join(names) + ' |', '| --- | ' + ' | '.join(['---'] * len(names)) + ' |']
    for key, label, percent in keys:
        values = []
        for name in names:
            numbers = [r[key] for r in all_results[name] if r[key] is not None]
            scale = 100 if percent else 1
            values.append(('无适用样本' if not numbers else f'{mean(numbers)*scale:.2f} ± {(stdev(numbers) if len(numbers)>1 else 0)*scale:.2f}' + ('%' if percent else '')))
        text.append('| ' + label + ' | ' + ' | '.join(values) + ' |')
    text += ['', '## 分母与解释', '',
             '- 每轮路由 150 条，非空槽位标注 100 条，规划 40 条（30 可行、10 无解），有答案 RAG 40 条、无答案 10 条。',
             '- 严格规划成功率另行重算：可行案例必须匹配所有金标槽位、往返城市和天数，且满足预算/时间；无解案例必须槽位匹配且实际搜索后返回空方案。仅解析失败不算正确拒绝。',
             '- 预算/时间满足率只统计已生成行程；须连同生成数量与严格成功率报告。无输出不能当作满足约束。规划价格、坐标及交通是冻结合成 fixture，不是现实旅行服务可用率。',
             '- Recall 只表示金标文档进入回答上下文；未测回答正确率或引用正确率，不用 Recall 代替答案质量。',
             '- 无答案拒答率是 RAG 组件的 abstained 状态，不保证 supervisor 的最终文案正确；当前组件拒答会返回空字符串并触发 harness 重路由，需另测最终答复，不能声称端到端拒答准确率。',
             '- 延迟含失败/重试，不含模型加载和建库；P95 是每轮分位数再汇总。不同任务混合延迟受样本比例影响。',
             '- 没有固定异常干预对照，不能从普通请求重试率推断失败恢复率或失败工具重复调用下降。', '',
             '## 数据隔离与人工检查', '',
             f"检查 {data_audit['pool_counts']['training']} 条本地训练问题（{data_audit['unique_pool_counts']['training']} 条规范化唯一问题）和 {data_audit['pool_counts']['slot_examples']} 条检索槽位示例；规范化完全重叠 {len(data_audit['exact_matches'])} 条。",
             f"字符相似候选 {len(data_audit['near_match_candidates'])} 条，详见 data_audit.json。这是候选筛查，不能证明语义去重。",
             '已有规划样本复用了意图样本的前 30 个问题，各任务指标不是独立数据来源；不能宣称 240 个独立问题。',
             '历史调参记录和基础模型预训练数据未知，本评测已被用于发现问题，当前集合属于开发基准，不能宣称严格独立测试集。',
             'human_review_sample.jsonl 固定抽取 30 条，覆盖困难意图/正常规划/无解/有答案及无答案 RAG。人工检查尚未完成，AI 检查不冒充人工标注；不会自动覆盖后续人工填写。', '',
             '## 使用边界', '',
             'predictions/ 保存完整预测副本，SHA256 见 measured_results.json；failure_examples.json 按首轮顺序保留路由/槽位/规划/RAG 失败案例，不只展示成功样例。硬件与标注风险见 REVIEW_NOTES.md。', '',
             '结果用于诊断和改进。若用于简历，明确写“本地合成开发基准、冻结规划 fixture、三次重复”，附该报告和失败样例；低分也如实披露。要声称泛化效果，需另建人工审校且未参与调参的冻结测试集。', '',
             '原始运行目录：']
    text += [f'- {run}' for run in runs]
    (output / 'RESULTS.md').write_text('\n'.join(text) + '\n', encoding='utf-8')
    print(json.dumps({'experiments': names, 'audit_exact_matches': len(data_audit['exact_matches']),
                      'near_match_candidates': len(data_audit['near_match_candidates']), 'output': str(output)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', nargs='*', type=Path, default=[])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--audit-only', action='store_true')
    args = parser.parse_args()
    if args.audit_only:
        args.output.mkdir(parents=True, exist_ok=True)
        result = audit(args.output)
        print(json.dumps({key: len(result[key]) for key in ('exact_matches', 'near_match_candidates', 'cross_task_duplicate_records')}))
    elif not args.runs:
        parser.error('--runs required unless --audit-only')
    else:
        make_report(args.runs, args.output)


if __name__ == '__main__':
    main()
