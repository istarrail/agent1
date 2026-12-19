# 攻略引用核验复测

2026 年 12 月 14 日使用 Qwen3.5-0.8B、m3e-small 和原有 58 道问题。每种检索策略使用 3 个种子，各运行 174 次。模型选择原文后，服务核对原文是否包含用户要求的费用、时间、地点、服务或预约渠道等信息。缺少必要信息时不展示引用，返回资料不足。

| 检索策略 | 静态无答案正确拒答，前 → 后 | 有答案命中引用和关键词，前 → 后 | 有答案误拒 | 实时提示 |
| --- | --- | --- | --- | --- |
| dense | 3/24 → 24/24 | 114/120 → 114/120 | 0/120 | 30/30 |
| hybrid | 0/24 → 24/24 | 114/120 → 114/120 | 0/120 | 30/30 |
| hybrid_rerank | 0/24 → 24/24 | 108/120 → 108/120 | 0/120 | 30/30 |

默认使用 dense。规则参考了本组 8 道静态无答案问题，3 次重复共享输入。这是回归验证，无法直接推算新问题的正确拒答率。40 道有答案题主要覆盖景点介绍与小吃，额外的单元测试用成对的支持与不支持引用检查具体服务。关键词存在仍不能保证语义完全匹配，单行未写全或使用未覆盖别称时也可能误拒。

[原对照报告](../20261214-guide-retrieval/RESULTS.md) · [运行配置](manifest.json) · [汇总](summary.json) · [逐条记录](predictions.jsonl)

在 backend 目录复测，输出应选择新目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -u -m evaluation.guide_retrieval_ablation --server D:\tools\llama.cpp\llama-server.exe --model models/qwen3.5-0.8b.gguf --embedding models/m3e-small.gguf --output .tmp/check-guide-repeat
```
