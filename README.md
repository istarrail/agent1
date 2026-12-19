# 迹录 Tracord

迹录是一个旅行记录和行程规划工具。旅行前可以存计划、设预算，让助手生成一份按天排列的行程。旅行结束后，可以在地图上点亮城市，回看那次旅行的账单和笔记。

**技术入口**　[聊天请求如何执行](#从一条消息读懂代码) · [本地启动](#在本地运行) · [测试和评测](#测试和评测) · [Qwen 与 MySQL 复测](backend/evaluation/reports/20261218-recheck/RESULTS.md)

## 项目能做什么

- **记录旅行**。点亮一座城市会建立旅行档案。在档案里可以记账、写笔记，也可以在「计划与预算」里对照同一座城市的分类预算和实际支出。
- **安排行程**。在聊天里描述出发地、目的地、天数、人数和预算，也可以从已保存的计划开始，补上出发日期和必去景点。结果按天列出交通、餐饮、住宿和游览安排，以及每项的估算费用。
- **在对话里记账和查攻略**。可以发「帮我记一笔杭州午饭 60 元」，也可以问「杭州有哪些景点？」。前者调用业务工具写入账单，后者从本地攻略文档里找相关内容。资料不足或涉及实时余票、天气时，助手会提示数据的限制。

本项目基于 Tracord 的旅行档案、自然语言记账、攻略知识库和 DFS 规划原型，新增 React + Leaflet Web 端，并扩展了规划约束、Agent 故障恢复和评测。 [上游项目](https://github.com/zapsyq/tracord_release)

### 足迹地图

在地图上选中一座城市，可以点亮它、查看旅行记录，或者进入这座城市的计划页。

![足迹地图，右侧可以点亮杭州或查看旅行记录](pictures/%E5%B1%8F%E5%B9%95%E6%88%AA%E5%9B%BE%202026-11-29%20201159.png)

## 试一次行程规划

在 Web 的「计划与预算」里给杭州存一份计划，设好预算，然后点「让 AI 帮我规划」。目的地和总预算会带入聊天框，再补几行就能发送。

![行程与预算页，左侧是城市计划，右侧是分类预算，右上角可以发起 AI 规划](pictures/%E5%B1%8F%E5%B9%95%E6%88%AA%E5%9B%BE%202026-11-29%20201310.png)

```text
出发地：上海
出发日期：YYYY-MM-DD
天数：2
人数：2
必去景点：西湖、灵隐寺
```

出发日期换成实际日期。想查看指定日期的车次和票价，去程和返程都要落在铁路预售期内。卡片会显示班次适用日期和查询时间。用到旧缓存或其他日期的班次时，卡片会标为参考。

在旅行助手里直接提出行程需求，或从「让 AI 帮我规划」发起请求，都可以留下规划草稿。只缺人数时，可以直接回复「人数 2 人」。生成后可继续发送「预算改成 2500」「不想去灵隐寺了」或「加一个宋城」。草稿按账号和版本保存在 MySQL，刷新当前标签页后可以继续修改，也可以从聊天记录里的卡片打开旧草稿。点「退出规划」可结束当前草稿的续改。

## 架构设计

Web 使用 React、TypeScript 和 Leaflet，通过 FastAPI 访问业务与聊天接口。MySQL 保存账单、笔记、预算和规划草稿，Redis 缓存验证码和规划数据。LangChain 负责模型和工具调用，LangGraph 编排行程规划。Qwen 和 m3e 由本地 llama.cpp 提供推理服务。

```mermaid
flowchart TD
    Web["Web · React / Leaflet"] --> API["FastAPI"]
    API -->|旅行、账单、计划和预算接口| Services["业务服务"]
    Services --> DB[("MySQL")]
    API -->|普通聊天| Route["意图识别"]
    API -->|从计划草稿发起规划| Plan["旅行规划工作流"]
    Route -->|意图不明确| Supervisor["Supervisor 选择子 Agent"]
    Route -->|命中明确意图| Agents["旅行、业务操作、闲聊 Agent"]
    Supervisor --> Agents
    Agents -->|行程| Plan
    Agents -->|攻略| Guide["检索 Chroma 攻略库"]
    Agents -->|记账、点亮城市| Services
    Plan --> Slots["提取或更新槽位"]
    Slots --> Check["检查出行条件"]
    Check -->|缺少条件| Clarify["保存草稿，提示补充"]
    Check -->|条件齐全| Fetch["并发读取交通与地点数据"]
    Fetch --> Search["DFS 搜索"]
    Search --> Result["校验预算、返回行程，保存草稿"]
```

普通聊天先识别意图，命中明确规则时直接进入对应的子 Agent，其他请求由 Supervisor 选择。Supervisor 路径上的 harness 检查空回复和工具失败，有明确失败标记时会移除对应子 Agent，再尝试路由。从已保存计划发起的请求带有规划模式，直接进入旅行规划工作流。 [Agent 调度](backend/app/agent/tracord_agent.py) · [聊天接口](backend/app/routers/agent.py)

跨城规划从当前请求或草稿读取约束，按天数推算返程日期，并发查询铁路、景点、餐厅和住宿。槽位提取和攻略问答分别使用 Chroma 中的独立集合。Web 根据 SSE 返回的结构化结果显示行程卡片和执行状态。 [槽位提取](backend/app/agent/travel/services/slot_filler.py) · [数据源](backend/app/agent/travel/data_source/data_sources.py)

## 从一条消息读懂代码

在旅行助手里发送「记账：杭州午餐20元，北京打车35元」。可以在两个城市的档案里分别核对 20 元餐饮和 35 元交通。如果换成「杭州午餐花了80元，贵吗？」或「不要记账，杭州午餐花了80元。」，这两条消息都不应新增账单。

| 阅读顺序 | 代码入口 | 可以观察什么 |
| --- | --- | --- |
| 1. 接收请求 | [chat](backend/app/routers/agent.py) · [ChatRequest](backend/app/schemas/agent.py) | 空白消息和非法草稿版本在执行前被拒绝。明确的批量记账可直接解析，其他请求按意图选择处理流程。 |
| 2. 合并并发请求 | [share_submission](backend/app/services/chat_submissions.py) | 同一事件循环内，同一用户用相同编号提交相同内容时，后来的请求等待首个请求的结果。并发复用编号发送不同内容会返回 409。 |
| 3. 核对候选账单 | [parse_batch](backend/app/services/billing_batches.py) · [validate_bills](backend/app/services/billing_validation.py) | 跨工具调用合计最多 50 笔。按城市、金额、分类及出现次数核对批量明细，保留相同金额的多笔消费。 |
| 4. 提交和重放 | [commit](backend/app/services/smart_billing.py) · [restore_result](backend/app/services/receipts.py) | 在 MySQL 事务内锁定用户行，再查回执。账单和回执一起提交或回滚。重放只返回公开字段，回执损坏时提示核对记录。 |
| 5. 返回结果 | [chat_response](backend/app/routers/chat_stream.py) · [Web 客户端](web/src/api.ts) | SSE 依次发送 start、可选的 stage、result 和 done。以 result 中的结构化状态判断业务结果。 |

**断线后怎么处理？** 对支持回执的记账和规划请求，客户端应在首次发送时生成 `request_id`，重发同一操作时沿用它。重新生成编号会被视为新提交。规划续改另带 `thread_id` 和整数 `revision`，避免旧页面覆盖新草稿。业务工具已启动且结果未知时，先核对记录，避免自动重试造成重复操作。

## 主要改动

- **Agent 调度**。明确意图直接进入对应流程，模糊请求交由 Supervisor。Harness 对瞬时超时做一次受控重试，对失败路由移除候选后再选。业务工具启动后发生异常时，引导用户核对操作结果。 [调度实现](backend/app/agent/tracord_agent.py)
- **行程约束**。DFS 按时间和总预算搜索交通、住宿和活动组合。必去景点排不全时，返回预算内的备选并指出未安排项。Web 可从已保存计划发起规划，草稿按账号与版本续改。 [规划器](backend/app/agent/travel/services/planner_engine.py)
- **第三方数据**。RollingGo 酒店查询通过 MCP 发现并调用工具。Redis 按城市和价格上限缓存酒店报价，铁路按方向和乘车日期缓存，并区分日期匹配与参考班次。 [酒店客户端](backend/app/agent/travel/data_source/rollinggo_client.py)


## 仓库目录

```text
backend/
  main.py               FastAPI 启动入口
  app/
    routers/            登录、地图、档案、计划、预算和聊天接口
    services/           业务逻辑，包含规划草稿和记账事务
    crud/ 和 models/     数据访问和 SQLAlchemy 模型
    agent/
      router.py         普通聊天的意图判断
      tracord_agent.py  Supervisor、子 Agent 与失败重路由
      workflows.py      行程规划与攻略问答的结果处理
      travel/           槽位提取、DFS、攻略检索与第三方数据源
      operation/       记账、查账单与点亮城市
      chat/            闲聊
      config/、data/   模型配置、攻略文本和槽位示例
  alembic/              数据库迁移
  scripts/              数据入库、调试与训练数据生成脚本
  models/               本地 GGUF 模型权重
  tests/                后端回归测试
  evaluation/           固定评测集、执行器与报告
web/
  src/pages/            地图、档案、计划预算与聊天页面
  src/api.ts            API 客户端和聊天响应读取
  tests/                Playwright 浏览器测试
pictures/               Web 界面截图
.github/workflows/      后端和 Web 的自动检查
```

## 在本地运行

下面的命令用 Windows PowerShell。准备 Python 3.13、MySQL 8、Redis、Node.js 22.12+ 或 24 LTS，以及 llama.cpp 的 llama-server。

### 后端

从仓库根目录进入 `backend`。已有虚拟环境或 `.env` 时，可以使用现有配置。

```powershell
Set-Location backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

在 `.env` 里填 MySQL 连接参数和 JWT 密钥，`DB_PASSWORD` 必填。启动 MySQL 并创建 `DB_NAME` 对应的空库，再执行迁移。注册需要 SMTP 和 Redis，规划也用 Redis 缓存。默认连接 `127.0.0.1:6379` 的第 0 个库，可用 `REDIS_HOST`、`REDIS_PORT` 和 `REDIS_DB` 覆盖。天地图给地图提供底图，高德用于景点和餐厅，RollingGo 用于查询住宿。 [配置模板](backend/.env.example)

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

### 模型与知识库

本地使用 `backend/models/` 下的两份 GGUF 权重。`qwen3.5-0.8b.gguf` 用于对话、工具调用和槽位提取，`m3e-small.gguf` 用于槽位示例和攻略文档的向量检索。克隆源码后需自行准备权重并放到这个目录，GGUF 文件已由 Git 忽略。 [模型配置](backend/app/agent/config/model.yml)

从仓库根目录打开两个 PowerShell 终端，分别启动对话和向量服务。

```powershell
Set-Location backend
llama-server -m ".\models\qwen3.5-0.8b.gguf" --host 127.0.0.1 --port 8080 --alias qwen --reasoning off
```

```powershell
Set-Location backend
llama-server -m ".\models\m3e-small.gguf" --host 127.0.0.1 --port 8081 --alias m3e --embedding --pooling mean --parallel 1 -b 512 -ub 512
```

回到 `backend` 终端，导入槽位示例和攻略文档，再启动 API。已有攻略索引也可以用同一条命令更新，导入器会按小节重建旧索引并保留城市文档 ID。Web 助手的「资料引用」可以展开查看回答用到的攻略原文。以后可以在 `backend/app/agent/data/` 追加按城市组织的 TXT 攻略或 PDF、CSV 文件，再运行攻略导入命令。

```powershell
.\.venv\Scripts\python.exe scripts/_load_slots.py
.\.venv\Scripts\python.exe -c "from app.agent.travel.services.vector_store import VectorStoreService; VectorStoreService().load_document()"
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

### Web

另开终端，从仓库根目录执行。

```powershell
Set-Location web
npm ci
npm run dev
```

Vite 默认把 `/api` 转发到 `127.0.0.1:8000`。后端换端口时，在 `web/.env.local` 里设置 `API_PROXY_TARGET`。 [本地 Web](http://127.0.0.1:5173/) · [API 文档](http://127.0.0.1:8000/docs) · [Web 部署说明](web/README.md)

## 测试和评测

2026-12-18 在 MySQL 8.0.46 上复测记账，28 组全部通过。4 个相同编号的并发请求只触发 1 次模型调用，写入 1 笔。改成 4 个独立编号后调用 4 次，写入 4 笔。三组固定对话共 83 段、122 轮，全部通过，意外写入和未完成却报成功均为 0。规划外部数据固定，部分请求由规则处理。见[复测数据与范围](backend/evaluation/reports/20261218-recheck/RESULTS.md)和[复现步骤](backend/evaluation/README.md#真实记账和多轮对话)。

如需用 LLaMA-Factory 微调工具调用能力，可从 `backend` 目录运行 `python scripts/gen_finetune_data.py`，导出 4 条 ShareGPT 格式的演示样例，涵盖意图路由、旅行规划、账单查询和闲聊。 [数据生成脚本](backend/scripts/gen_finetune_data.py)

2026-12-18 重跑 432 次 Supervisor 对照，启用重路由与同助手重试后，首次误路由恢复 27/36 次，正确助手首次超时恢复 36/36 次。首次误路由的恢复数低于上次记录，详见[失败样本](backend/evaluation/reports/20261218-recheck/harness/misses.json)。

2026-12-12 的历史对照用同一份本地 Qwen3.5-0.8B 在生产 Supervisor 上完成三组故障对照，共 432 次执行。首次误路由时，开启 Harness 重路由后恢复率从 0/36 提升到 30/36。正确子 Agent 首次超时时，加入一次同子 Agent 重试后，恢复率从 0/36 提升到 36/36，该场景的 P95 从 30.52 秒降至 15.26 秒。子 Agent 使用固定响应，超时通过立即抛出异常注入。 [Harness 实测报告](backend/evaluation/reports/20261212-harness/RESULTS.md)

后端命令在 `backend` 目录运行。固定评测集包含 150 条意图与槽位、40 道规划题和 50 条攻略问答。多日等待策略修复后，40 道冻结规划题的严格成功数从 26 增至 40，其中 10 道预期无解。`--validate-only` 离线检查数据完整性。 [规划复测](backend/evaluation/reports/20261121/RESULTS.md) · [评测脚本用法](backend/evaluation/README.md)

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m pytest -q --basetemp=.tmp/pytest-manual -p no:cacheprovider
.\.venv\Scripts\python.exe -m evaluation.execute --validate-only
```

Web 命令在 `web` 目录运行。Windows 本地的 Playwright 配置默认使用 Edge，GitHub Actions 使用 Chromium。 [浏览器测试说明](web/README.md#测试)

```powershell
npm test
npm run build
npm run test:e2e -- app.spec.ts --workers=2
```

## 数据与许可

MySQL 保存账号和旅行记录，Chroma 保存从攻略和槽位示例生成的向量索引。景点、餐厅和铁路数据按需查询，运行缓存留在本机。车次、票价和营业信息请以实际服务方为准。

代码沿用上游的 Apache 2.0 许可。模型权重和实际环境变量由使用者自行准备。 [LICENSE](LICENSE) · [原项目](https://github.com/zapsyq/tracord_release)
