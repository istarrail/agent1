# 固定评测与消融实验（v2）

本目录提供可执行的**受控组件评测**：真实本地模型路由、槽位生成、m3e/Chroma 检索、`Planner.search()` 和生产 supervisor/harness。规划使用冻结的交通/景点/酒店 fixture，便于四组公平比较，不调用实时地图、12306，也不写入用户业务数据。它不等同于完整生产系统的端到端性能测试；记账/城市工具在此只测路由，实际业务行为由 pytest 验证。

## 当前验证状态

2026-11-18 已完成基础组和基础+RAG+harness 组各 240 条×3 轮，共 1440 条真实预测。三轮均值：路由均为 88.00%，槽位整条匹配从 0% 到 94.33%，严格规划成功率从 0% 到 60.00%；RAG 组过滤后 Recall@5 为 100%，但组件无答案拒答率仅 30.00%。详见 [完整结果](reports/20261118/RESULTS.md) 与 [审计/检查记录](reports/20261118/REVIEW_NOTES.md)。复现汇总命令（需两组各三轮完成）：

```powershell
.\.venv\Scripts\python.exe -m evaluation.execute --only base --output evaluation/results/20261118-base-bounded
.\.venv\Scripts\python.exe -m evaluation.execute --only base --diagnostic-rag --output evaluation/results/20261118-rag-bounded
.\.venv\Scripts\python.exe -m evaluation.report_results --runs evaluation/results/20261118-base-bounded evaluation/results/20261118-rag-bounded --output evaluation/reports/20261118
```

重新运行须换用尚不存在的结果目录，汇总时传入对应新路径。基础组 vs 基础+RAG+harness 同时改变两个因素，只支持整体描述，不能证明 harness 的单独因果收益。现有 240 条任务记录含 30 个跨任务重复问题，历史调参隔离未知，按合成开发基准报告。

2026-11-17：48 项 pytest 通过；v2 数据校验通过；已实跑基础模型小样本与 base+RAG+harness 诊断，各 3 条。诊断中真实 m3e 检索返回的 `doc_id` 与金标一致，真实规划器生成了往返行程。基础组样本存在槽位抽取失败，结果照实保留。

**尚未完成四组完整实验**：配置中的 `tracord-tool-calling-lora.gguf` 尚不存在。不能把其他来源不明的 GGUF 改名充当 LoRA，不能把本次诊断结果用于简历效果结论。

## 安装与验证

在 `D:\项目\agent1\tracord-personal\backend` 的 PowerShell 中执行，所有输出位于 D 盘：

```powershell
# 如已有依赖则不必重复安装；测试额外需要 pytest/pytest-asyncio/httpx/aiosqlite
.\.venv\Scripts\python.exe -m pip install -e ".[test]" --cache-dir D:\项目\pip-cache
.\.venv\Scripts\python.exe -m pytest -q --basetemp=.tmp/pytest-manual -p no:cacheprovider
.\.venv\Scripts\python.exe -m evaluation.execute --validate-only
.\.venv\Scripts\python.exe -m evaluation.execute --preflight
```

每次测试可选择新的 `--basetemp` 目录。CI 已配置 Python 3.13、pytest 和数据校验，远端执行需推送代码后查看 Actions。

## 一条命令运行

每次模型响应上限为 protocol.max_output_tokens（当前 512），请求超时 45 秒，禁止 SDK 自动重试。该预算适用于路由、槽位和 RAG 回答，不限制规划器产生的行程 JSON。正式对比必须使用相同预算；预算截断/格式错误照实计失败。

先核对 `ablations.yml` 中 llama-server、基础模型、embedding 模型和 LoRA 的实际路径。LoRA 必须是与该基础模型兼容的 GGUF adapter，包含训练记录；执行器通过 `--lora` 加载，不会自动训练或下载。若仅持有合并后的微调模型，需要另外实现并记录对应加载方案，不能直接作为 adapter 填入。

```powershell
# 无 LoRA 时先检查基础组，每种任务取 1 条，共 3 条；smoke=true
.\.venv\Scripts\python.exe -m evaluation.execute --only base --limit 1 --repeats 1

# 验证真实 RAG，输出组名为 base_rag_diagnostic，不冒充 LoRA 消融
.\.venv\Scripts\python.exe -m evaluation.execute --only base --diagnostic-rag --limit 1 --repeats 1

# LoRA 准备完毕后，四组各跑 240 条、重复三次，共 2880 条预测
.\.venv\Scripts\python.exe -m evaluation.execute
```

基础组、LoRA、LoRA+RAG、LoRA+RAG+harness 共用样本顺序、温度、并发度 1；各轮请求使用 seed+repeat，规划器也设置随机种子。不同硬件/推理库仍可能存在数值差异。harness 关闭时单次执行，开启时使用真实的结构化验收和重路由。固定实验顺序可能有热机影响，正式报告需披露。

也可使用同一个基础模型，单独切换检索和 harness：

```powershell
.\.venv\Scripts\python.exe -m evaluation.execute --only base base_rag base_harness base_rag_harness --repeats 1 --output evaluation/results/base-rag-harness
```

这四组不需要 LoRA。可用 `--case-id` 指定样本做快速验证，清单会记录实际样本 ID，并将结果标为小样本。规划记录带有槽位提取、fixture 准备和搜索耗时，攻略记录带有检索与回答耗时。当前执行器使用新版结构化槽位和严格总预算搜索，攻略与线上共用检索阈值、证据判断及实时信息提示。11 月 18 日的历史报告使用旧实现，直接并列时需要注明实现与运行口径变化。

默认独占 `18080/18081`，不会终止用户现有 `8080/8081` 服务；端口占用会直接报错。embedding 使用 `--pooling mean`。执行器启动/关闭自己创建的进程，模型健康检查超时 90 秒，请求有超时且记录错误。运行失败时保留已写入 JSONL，不会伪造补齐结果。

结果默认写入 `evaluation/results/时间戳/`；可通过 `--output` 指定一个**尚不存在**的目录。

- `manifest.json`：数据/语料/模型/执行器源码和提示词哈希、配置、包版本、系统、smoke/diagnostic 标记。
- `组名/repeat-N.jsonl`：每条预测、实际槽位输出、检索 doc_id、行程、重试、错误和耗时。
- `组名/repeat-N.metrics.json`：单轮指标与各项分母。
- `summary.json`：各组指标的三轮均值、样本标准差和轮数 n。
- `model.log`、`embedding.log`：推理进程日志。

只需重新统计已有预测时：

```powershell
.\.venv\Scripts\python.exe -m evaluation.run evaluation/results/某次运行/base/repeat-1.jsonl --output evaluation/results/recomputed.json
```

## 数据与 RAG ID

v2 包含 150 条意图/槽位、40 个规划、50 条 RAG；每个任务内问题文本唯一。包含口语、省略、错别字、歧义/修正、未知城市、低预算，以及缺酒店/回程/餐厅、提前返程等无解案例；RAG 有 40 条可回答、10 条无答案查询。

这些仍是**人工编写规则生成的合成样本，未完成人工复核**。唯一问题不代表独立分布，部分模板仍相似。发布指标前须人工检查金标、划分开发集与冻结测试集，并核对与训练/槽位示例的语义重叠。不得拿评测样本调参后继续宣称独立测试效果。

`datasets/v2/manifest.json` 固定数量及规范化 LF 文本 SHA256；执行器校验样本唯一性和语料哈希。v1 仅作历史记录。`python -m evaluation.build_dataset` 可重建当前 v2，正式冻结后语料/标注变化应复制发布新版本并更新配置，避免覆盖已报告版本。

`document_ids.py` 为实际生产入库和评测共用：`doc_id` 来源于文件名+城市标题，`chunk_id` 加入内容哈希和序号。金标引用真实语料对应的 `doc_id`，检索从 Document.metadata 读取。改正文会更新 chunk_id，同文件名同标题的 doc_id 保持稳定；标题/文件名变化则需重新标注。PDF/CSV 按来源文件定义文档身份。

历史生产 Chroma 需要重新调用 `VectorStoreService().load_document()`，补齐 metadata 和显式 chunk ID。先备份生产向量库与 md5 文件，使用实际 embedding 配置在 backend 运行：

```powershell
.\.venv\Scripts\python.exe -c "from app.agent.travel.services.vector_store import VectorStoreService; VectorStoreService().load_document()"
```

新入库成功后才删该 source 的旧块；失败保留旧版本并记录日志。**本次测试没有替你迁移生产向量库**。评测使用结果目录内全新的独立 Chroma，无需先迁移生产数据。

## 指标口径

| 指标 | 分母与含义 |
| --- | --- |
| route_accuracy | 仅 intent_slot；首次路由与金标匹配 |
| slot_exact_match / slot_f1 | 仅有非空槽位标注的 intent_slot；五个字段的整条匹配 / 字段值对宏平均 F1；不奖励闲聊的空标注 |
| tool_success_rate | tool_success 非 null 的记录；本执行器指规划生成可用行程或有答案 RAG 找到阈值内上下文。无答案 RAG 一律置 null（含异常和错误回答），由拒答指标评分；不是全系统所有工具调用成功率 |
| planning_success_rate | 所有 plan；可行金标须生成完整天数且不超金标预算、无时间冲突；无解金标须正确拒绝。无解是成功拒绝，tool_success 仍可为 false |
| budget_overrun_rate / time_conflict_rate | 所有 plan；没有产出行程时为 false，必须与规划成功率共同报告，不能单独用零违规说明规划好 |
| retry_rate | 全部记录；该请求是否发生第二次及以上子 agent 尝试。不是失败调用次数比例 |
| latency P50/P95 | 每请求墙钟时间，包含重试和失败；不含模型加载/建库；另输出分任务延迟 |
| rag_recall_at_5 | 仅 40 条有答案 RAG；原始 Top-5 先按 score <= 0.68 过滤，retrieved_ids 和回答上下文取自同一批文档；按返回顺序去重 doc_id 后计算相关文档召回，逐查询平均 |
| rag_no_answer_accuracy | 仅 10 条无答案 RAG；是否显式拒答 |

不适用的指标输出 null，缺字段、未知任务或非法布尔值报错。预测异常保留 error 并计入失败，延迟照计。空检索不填假 ID。Recall 衡量检索，不评价最终答案正确性；正式报告还需人工审查答案忠实度。无 RAG 的组不检索，Recall 为 0，模型仍可在槽位任务使用自身能力。

## 测试边界与简历使用

检索预测额外保留 raw_retrieved_ids 供诊断，它不参与 Recall。新 manifest 用 rag_metric_protocol 标识本次口径；旧结果未保留检索分数，不能只重新统计旧 JSONL 修复阈值问题，必须重新执行评测。无答案样本的异常仍保留 error，并在拒答指标中计失败，不混入工具成功率。

pytest 包含真实 Planner 固定 fixture（成功/跨天/预算/酒店/返程/餐厅/时间约束）、结构化 harness（空回复/异常/连续失败/耗尽/关闭）、RAG 增量更新、混合任务指标、SQLite 跨用户仓储隔离、ASGI 鉴权/刷新/旅行 API，以及模拟模型的四组×三轮调度测试。模拟调度通过不代表四组模型效果已验证；ASGI 测试中 agent 使用替身，不覆盖真实 LLM+MySQL+Redis+Flutter 全链路。

正式写简历前，先完成真实 LoRA 适配、数据人工复核、完整三轮实验并保留结果目录。报告中写明合成/冻结语料与离线 fixture、任务分母、硬件和模型哈希；附失败案例。48 项测试通过是回归证据，不能替代规划成功率或准确率。
