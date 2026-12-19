# 并发提交合并实测

2026 年 12 月 14 日沿用[上轮环境](../20261214-billing-mysql/RESULTS.md)和相同输入。本地 Qwen3.5-0.8B、MySQL 8.0.46 InnoDB，FastAPI 进程内 ASGI，26 组检查通过。以模型 HTTP 响应计数，整轮由 38 次降至 35 次。

| 场景 | 模型调用，上轮 → 本轮 | 本轮账单 | 本轮回执 |
| --- | --- | --- | --- |
| 同一账号同时发 4 次相同编号的杭州午餐请求 | 4 → 1 | 1 | 1 |
| 4 次相同内容、不同编号 | 4 → 4 | 4 | 4 |

重复组 4 个响应一致，事后重放未增加模型调用。12 个独立数据库连接并发验证和第二笔插入失败回滚均通过。这里只统计固定场景中的调用数，无法由单轮数据估计线上吞吐。

同一事件循环内按账号和请求编号合并，内容冲突返回 HTTP 409。等待方断开不会取消原请求。原请求中断后等待方收到可重试提示。跨进程仍依赖 MySQL 回执保证记账幂等，可能重复推理。

[汇总](summary.json) · [逐条记录](predictions.jsonl) · [脚本](../../billing_live.py)

在 backend 目录使用本机 MySQL 与独立临时库复测，要求端口 8080 空闲。

```powershell
.\.venv\Scripts\python.exe -X utf8 -u -m evaluation.billing_live --output .tmp/check-coalescing-repeat
```
