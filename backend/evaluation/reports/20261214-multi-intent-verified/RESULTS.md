# 组合记账复测 · 2026-12-14

本轮复用 conversations_v1.jsonl 的 34 组对话。原来的 5 组失败样例参与了修复，结果衡量回归表现，不能外推到任意中文指令。评分条件、问题和预期结果均保持不变。

| 范围 | 修复前 | 本轮 |
| --- | ---: | ---: |
| 完整对话 | 29/34 | 34/34 |
| 单轮响应与持久化结果 | 38/43 | 43/43 |
| 混合意图 | 1/6 | 6/6 |
| 明确禁止写入时发生写入 | 0 | 0 |
| 未完成却报告成功 | 0 | 0 |

## 实际行为

- 武汉早餐入账后读取本次行程总额。长沙午餐入账和点亮岳阳在同一事务提交。深圳晚餐入账时，广州地铁费未写入，也未新建广州行程。
- 无锡打车入账后返回鼋头渚，广州咖啡入账后返回肠粉。两条均附本地原文。无锡条目是本轮新增的本地编辑资料，未联网核实实时信息。v2 的 50 条原攻略标注已重新核对，仅更新语料指纹。
- 组合模式要求先明确一笔消费的城市、类别与阿拉伯数字金额，随后可附带排除一笔消费、点亮一个城市、查询本次合计或指定城市的推荐。不能确定范围时先澄清。攻略无有效证据时保留已确认的账单，返回部分完成，推荐可单独重试。
- 明确的组合记账用规则拆分。攻略证据由本机 m3e-small 和 Qwen3.5-0.8B 检索、选取，数据库事务在检索后开启。同编号重试直接返回原结果，包括当时合计和引用。对话复测后补充了明确否定的专项提示，后续记账回归覆盖该分支。

## 环境及并发

本地 FastAPI ASGI、SSE、独立 Chroma 索引和临时 MySQL 8.0.46。行程规划使用固定交通、酒店和景点数据。临时数据库已清理。

[记账回归](../20261214-multi-mysql/summary.json) 通过 28/28 组。新增两组数据库层并发各用 12 个独立连接，同编号仅一笔 20 元，12 个不同编号得到 12 笔，回执合计覆盖 20 至 240 元的全部 20 元倍数，两组均只有杭州和北京各一条城市及行程记录。详见[并发明细](../20261214-multi-mysql/predictions.jsonl)。

## 部署与复现

在 backend 下使用项目虚拟环境。部署后端前对目标库运行 `python -m alembic upgrade head`，新增可空的 bill_submissions.outcome 字段，保留旧回执。通过项目原有的 VectorStoreService.load_document() 流程更新攻略索引。本次仅迁移临时库并构建隔离索引。

本地模型端口 8080 和 8081 空闲时依次运行以下命令，每次选择新的结果目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m evaluation.conversations_live --output evaluation/reports/recheck-conversations
.\.venv\Scripts\python.exe -X utf8 -m evaluation.billing_live --output evaluation/reports/recheck-billing
```

[对话明细](predictions.jsonl) · [对话汇总](summary.json) · [环境与文件指纹](manifest.json)
