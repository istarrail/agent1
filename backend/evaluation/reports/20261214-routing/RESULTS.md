# 意图路由对照与复测

2026 年 12 月 14 日，本地 Qwen3.5-0.8B 和 m3e-small 使用 CPU 推理。以旅行、业务操作、闲聊三类子助手为目标。12 条历史输入和 24 条新增输入每类各占三分之一。先固定旧规则的分流结果，再修改规则。每条只跑一个种子，温度 0，最多生成 96 个 token。线上模型温度和运行环境可能不同。

## 主要结果

| 策略 | 原 12 条选对 | 新增 24 条选对 | 合计选对 | Qwen 路由调用 |
| --- | --- | --- | --- | --- |
| 仅旧规则 | 2 | 3 | 5，另 31 条未分流 | 0 |
| 仅新规则 | 7 | 13 | 20，另 16 条未分流 | 0 |
| m3e 最近例句 | 9 | 22 | 31 | 0 |
| 全部交给 Qwen Supervisor | 7 | 19 | 26 | 41 |
| 旧规则加 Supervisor | 8 | 20 | 28 | 36 |
| 新规则加 Supervisor | 12 | 24 | 36 | 16 |

规则优先方案复用相同输入的 Supervisor 实测选择，跳过规则命中的输入，按剩余请求统计模型调用。两组规则都没有把已直接分流的输入送错子助手。新规则的组合结果中，首次正确 36 次，没有触发补选。强制 Supervisor 组首次正确 26 次，5 次补选未增加正确数。汇总中的组合 P95 仅估算 Supervisor 耗时，规则命中的这一部分按零计。

另行复跑实际 TracordAgent.execute_stream 路由，保留默认规则并使用本地 Qwen。共 36 次调用，正确 36 次，与组合预测一致 36 次，直接分流 20 次，Qwen 路由调用 16 次。子助手只记录调用并返回自身名称，不提供正确答案反馈。未执行真实业务、写入数据库或核算下游工具调用。

## 选择与边界

保留高置信规则加 Supervisor。扩大明确闲聊、问候及历史查账的直接分流。查账时只提供 get_bills，模型返回其他工具调用会被拦截。测试覆盖记账和点亮城市两种错误调用。

m3e 对每类使用 5 条手工例句，按最大余弦相似度分类，无阈值。它把原样本中的 3 条出行需求分到了操作助手。在另 150 条 v2 意图样本中，m3e 选对 60 条，86 条非操作请求被选到操作助手。新规则直接分流 15 条，15 条正确。该组没有跑 Qwen，不能据此计算组合准确率。当前保留 m3e 作为实验对照。

历史报告的 75% 为强制 Supervisor、子助手按答案判错后可重路由、12 个输入各重复 3 次的任务恢复结果。本轮只测选路，未引入正确答案反馈。输入在规则开发时可见，结果用于回归，不能据此推断线上准确率。

[规则基线](../../datasets/route_baseline.json) · [新增样例](../../datasets/route_extra.jsonl) · [配置](manifest.json) · [逐条对照](predictions.jsonl) · [汇总](summary.json) · [实际分发](verified.jsonl)

## 复现

在 backend 目录运行。需本机路径中可用的 llama-server、models 下两份权重和空闲端口 18124、18125。第一条命令使用已有基线并要求新输出目录，第二条复用同一目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m evaluation.route_comparison --output .tmp/route-comparison-repeat
.\.venv\Scripts\python.exe -X utf8 -m evaluation.verify_routes .tmp/route-comparison-repeat
```
