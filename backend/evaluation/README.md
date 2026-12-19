# 固定评测与消融实验（v2）

评测使用本地 llama.cpp 模型、m3e/Chroma 和固定样本。行程搜索使用冻结的交通、景点和酒店数据，故障对照使用生产 Supervisor 与固定子 Agent 响应。评测范围包括选路、槽位、规划约束和检索，线上服务延迟及业务写入由独立的集成测试覆盖。

## 真实记账和多轮对话

[2026-12-18 复测](reports/20261218-recheck/RESULTS.md)覆盖记账并发、回执、回滚、多轮追问和故障恢复。只想检查代码时可跳到[安装与验证](#安装与验证)，执行 pytest 和 `--validate-only`。后者只检查样本与语料。

在 `backend` 下使用已安装依赖的虚拟环境，准备 [README 中的两份权重](../../README.md#模型与知识库)，并将 `llama-server` 加入 PATH。脚本自行启动和关闭推理服务，依次运行以便复用 8080、8081 端口。故障对照单独用 18082。记账和对话读取本机 MySQL 配置，账号需要有权限创建、迁移和删除随机命名的 `tracord_eval_*` 临时库。每个进程退出前检查输出中的 `Temporary database removed`。

```powershell
$run = "evaluation/results/recheck-$(Get-Date -Format yyyyMMdd-HHmmss)"
$python = ".\.venv\Scripts\python.exe"
& $python -m evaluation.billing_live --output "$run/billing"
& $python -m evaluation.conversations_live --output "$run/original"
& $python -m evaluation.conversations_live --generalization --output "$run/generalization"
& $python -m evaluation.conversations_live --fresh --output "$run/fresh"
& $python -m evaluation.harness_ablation --server (Get-Command llama-server).Source --gpu-layers 99 --repeats 3 --output "$run/harness"
```

每次选择新目录。先看各目录的 `summary.json`，再按样本 ID 查 `predictions.jsonl`。对话按整段统计，任一轮失败则整段失败。核对 `passed_turns`、`unexpected_writes` 和 `incomplete_success`，进程正常退出只表示执行结束。规划使用固定交通和地点数据，规则能够直接处理部分请求。故障对照中的 432 次请求单独统计。

## 历史组件评测

2026-11-18 已完成基础组和基础+RAG+harness 组各 240 条×3 轮，共 1440 条真实预测。三轮均值：路由均为 88.00%，槽位整条匹配从 0% 到 94.33%，严格规划成功率从 0% 到 60.00%；RAG 组过滤后 Recall@5 为 100%，但组件无答案拒答率仅 30.00%。详见 [完整结果](reports/20261118/RESULTS.md) 与 [审计/检查记录](reports/20261118/REVIEW_NOTES.md)。重跑并汇总这两组配置可用以下命令。

```powershell
.\.venv\Scripts\python.exe -m evaluation.execute --only base --output evaluation/results/20261118-base-bounded
.\.venv\Scripts\python.exe -m evaluation.execute --only base --diagnostic-rag --output evaluation/results/20261118-rag-bounded
.\.venv\Scripts\python.exe -m evaluation.report_results --runs evaluation/results/20261118-base-bounded evaluation/results/20261118-rag-bounded --output evaluation/results/20261118-recomputed
```

重新运行须换用尚不存在的结果目录，汇总时传入对应新路径。基础组 vs 基础+RAG+harness 同时改变两个因素，只支持整体描述，不能证明 harness 的单独因果收益。现有 240 条任务记录含 30 个跨任务重复问题，历史调参隔离未知，因此将结果记为合成开发集指标。

## 安装与验证

从仓库根目录进入 `backend`，在 PowerShell 中执行。

```powershell
# 如已有依赖则不必重复安装；测试额外需要 pytest/pytest-asyncio/httpx/aiosqlite
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m pytest -q --basetemp=.tmp/pytest-manual -p no:cacheprovider
.\.venv\Scripts\python.exe -m evaluation.execute --validate-only
.\.venv\Scripts\python.exe -m evaluation.execute --preflight
```

每次测试可选择新的 `--basetemp` 目录。GitHub Actions 运行后端测试和数据完整性校验。

## 单独测 harness

用同一份本地 Qwen GGUF 比较三组：关闭 harness、仅重路由、重路由加同一子 Agent 超时重试。测试请求经过生产 Supervisor，子 Agent 使用固定响应，分别测无注入、首次误路由、正确子 Agent 首次超时和持续故障。12 条输入默认执行 3 轮，每轮对同一个输入和场景共用种子，并交替调整三组的执行顺序，共 432 次请求。评测不会调用外部数据源或写业务库。

命令从 `backend` 目录执行。将 llama-server 加入 `PATH`，或把下方 `--server` 参数替换成可执行文件路径。`--gpu-layers` 默认为 0，可按设备调整。每次运行使用新的输出目录。

~~~powershell
.\.venv\Scripts\python.exe -m evaluation.harness_ablation --server (Get-Command llama-server).Source --gpu-layers 99 --repeats 3 --output evaluation/results/harness-v1-local
~~~

输出的 `predictions.jsonl` 包含模型原始选路、实际执行选路、子 Agent 调用和耗时。`supervisor_reselections` 统计重新进入 Supervisor 的次数，`child_timeout_retries` 统计同一子 Agent 的超时重试次数。`summary.json` 按场景和策略汇总两个计数、成功数、受控失败数和 P50/P95。 [样本](datasets/harness_v1.jsonl) · [三组对照](reports/20261212-harness/RESULTS.md) · [历史开关对照](reports/20261130/RESULTS.md)

在线上，普通聊天的高置信度直连和 Supervisor 路径共用一次超时重试。业务 Agent 的任意工具一旦开始运行，若后续抛出异常，后端返回 `operation_outcome_unknown`，Web 收起该请求的重发入口并提示用户核对记录。显式旅行规划与草稿续改由独立工作流执行。故障注入立即抛出超时，报告中的延迟不包含真实网络等待或业务工具耗时。

## 运行组件评测

默认配置包含四组 Qwen 对照，分别为基础模型、基础模型加 RAG、基础模型加 Harness、基础模型加两者。每组共用固定样本、种子和温度，默认重复三轮。运行时输出上限为 512 tokens，请求超时 45 秒。

| 配置 | 默认值 | 环境变量 |
| --- | --- | --- |
| llama-server | 从 `PATH` 查找 `llama-server` | `LLAMA_SERVER` |
| 对话 GGUF | `models/qwen3.5-0.8b.gguf` | `TRACORD_BASE_MODEL` |
| 向量 GGUF | `models/m3e-small.gguf` | `TRACORD_EMBEDDING_MODEL` |

相对路径从 `backend` 解析。可以复制 `evaluation/ablations.yml` 到已忽略的 `evaluation/ablations.local.yml`，修改后用 `--config` 加载。有兼容的 GGUF LoRA adapter 时，在本地配置的实验项中填写 `lora` 路径，执行器会通过 `--lora` 加载。合并后的 GGUF 模型使用 `base_model` 配置。

~~~powershell
.\.venv\Scripts\python.exe -m evaluation.execute --preflight
.\.venv\Scripts\python.exe -m evaluation.execute --only base --limit 1 --repeats 1
.\.venv\Scripts\python.exe -m evaluation.execute --output evaluation/results/base-rag-harness
~~~

`--case-id` 可限定样本，`--limit` 按任务限制数量。报告会标记小样本运行。历史报告使用当时的代码与指标口径。

如需查看微调的工具调用数据格式，可运行 `python scripts/gen_finetune_data.py`。命令导出四条演示样例，已有训练数据保存在 `train_data/`。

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

新入库成功后清理同一来源的旧块，失败则记录日志并保留已有数据。组件评测在结果目录内创建独立 Chroma。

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

不适用的指标输出 null，缺字段、未知任务或非法布尔值报错。预测异常保留 error 并计入失败，延迟照计。Recall@5 只统计阈值过滤和上下文裁剪后实际提供给模型的文档 ID。对于带参考答案的样本，另报答案关键词命中率，以及在金标文档的核验引用里命中该关键词的比例。两项指标都以这些有答案的样本为分母，拒答计未命中。关键词匹配无法判断整份回答的事实正确性，引用是否支持回答的各项陈述仍需人工核对。

## 测试边界

检索预测额外保留 raw_retrieved_ids 供诊断，它不参与 Recall。新 manifest 用 rag_metric_protocol 标识本次口径；旧结果未保留检索分数，不能只重新统计旧 JSONL 修复阈值问题，必须重新执行评测。无答案样本的异常仍保留 error，并在拒答指标中计失败，不混入工具成功率。

pytest 包含真实 Planner 固定 fixture（成功/跨天/预算/酒店/返程/餐厅/时间约束）、结构化 harness（空回复/异常/连续失败/耗尽/关闭）、RAG 增量更新、混合任务指标、SQLite 跨用户仓储隔离、ASGI 鉴权/刷新/旅行 API，以及模拟模型的四组×三轮调度测试。模拟调度通过不代表四组模型效果已验证；ASGI 测试中 agent 使用替身，不覆盖真实 LLM+MySQL+Redis+Flutter 全链路。

历史报告记录所用的冻结样本、工具数据、指标分母和运行指纹。

## 正式接口 Harness 对照

从 `backend` 运行下面的命令。需安装 `.[test]` 依赖，并配置本地开发用的 `.env`。将模型和服务程序路径替换为本机路径，输出目录应为新目录。

```powershell
.\.venv\Scripts\python.exe -m evaluation.api_ablation --server "路径\llama-server.exe" --model "路径\qwen3.5-0.8b.gguf" --output evaluation/results/api-harness --repeats 3
```

脚本使用真实本地模型、FastAPI 鉴权路由、生产工具和内存 SQLite。规划使用固定交通及地点数据。每个用例按种子配对运行 Harness 开关两组，交替执行顺序。输出包含冻结数据和模型指纹、逐条选路、故障是否触发、数据库写入行数和各组统计。 [2026-12-14 实测](reports/20261214-api-harness/RESULTS.md)

记账路由与回执校验更新后，使用同一模型、用例和种子复测了两组。组件脚本 `harness_ablation.py` 仍通过显式指定入口来测 Supervisor，接口脚本则使用当前生产路由。 [记账复测](reports/20261214-api-billing/RESULTS.md)

## 攻略检索对照

在 `backend` 运行以下命令，将三个路径换成本机文件。评测使用独立内存 Chroma，三种策略共用同一索引和回答流程。

```powershell
.\.venv\Scripts\python.exe -m evaluation.guide_retrieval_ablation --server "路径\llama-server.exe" --model "路径\qwen3.5-0.8b.gguf" --embedding "路径\m3e-small.gguf" --output evaluation/results/guide-retrieval
```

运行时用 `TRACORD_GUIDE_RETRIEVAL` 选择 `dense`（默认）、`hybrid` 或 `hybrid_rerank`，修改后重启后端。BM25 从 Chroma 当前的攻略片段加载到进程内，重新导入攻略后重启后端以刷新 BM25 索引。 [实测报告](reports/20261214-guide-retrieval/RESULTS.md)
