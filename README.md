# 迹录 Tracord

迹录是一个旅行记录和行程规划工具。旅行前可以存计划、设预算，让助手生成一份按天排列的行程。旅行结束后，可以在地图上点亮城市，回看那次旅行的账单和笔记。

[English](README.en) · [原项目](https://github.com/zapsyq/tracord_release)

## 项目能做什么

- **记录旅行**。点亮一座城市会建立旅行档案。在档案里可以记账、写笔记，也可以在「计划与预算」里对照同一座城市的分类预算和实际支出。
- **安排行程**。在聊天里描述出发地、目的地、天数、人数和预算，也可以从已保存的计划开始，补上出发日期和必去景点。结果按天列出交通、餐饮、住宿和游览安排，以及每项的估算费用。
- **在对话里记账和查攻略**。可以发「帮我记一笔杭州午饭 60 元」，也可以问「杭州有哪些景点？」。前者调用业务工具写入账单，后者从本地攻略文档里找相关内容。资料不足或涉及实时余票、天气时，助手会提示数据的限制。

原版提供 Flutter 客户端、旅行记录、自然语言记账、攻略知识库和 DFS 规划器。我在这套后端上加了 Web 端，主要改了从保存预算到生成行程的流程。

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

出发日期换成实际日期。想查看指定日期的车次和票价，去程和返程都要落在铁路预售期内。卡片会显示班次适用日期和查询时间。用到旧缓存或其他日期的班次时，卡片会标为参考。要改预算，可以直接从行程卡片回到原请求。

## 系统怎么运行

Web 用 React、TypeScript 和 Leaflet，移动端沿用 Flutter。两个客户端都访问 FastAPI。账单、笔记和预算等业务数据由 SQLAlchemy 写入 MySQL，数据库迁移由 Alembic 管理。注册验证码使用 Redis。Agent 用 LangChain 和 LangGraph 编排，Qwen 对话模型和 m3e 向量模型分别由本地的 llama.cpp 服务提供。

```mermaid
flowchart TD
    Web["Web · React / Leaflet"] --> API["FastAPI"]
    App["移动端 · Flutter"] --> API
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
    Plan --> Slots["提取出行条件"]
    Slots --> Search["读取交通与地点数据，运行 DFS 搜索"]
```

普通聊天先识别意图，命中明确规则时直接进入对应的子 Agent，其他请求由 Supervisor 选择。Supervisor 路径上的 harness 检查空回复和工具失败，有明确失败标记时会移除对应子 Agent，再尝试路由。从已保存计划发起的请求带有规划模式，直接进入旅行规划工作流。 [Agent 调度](backend/app/agent/tracord_agent.py) · [聊天接口](backend/app/routers/agent.py)

一次跨城规划先从草稿读取预算等已明确的字段，缺少的条件可由槽位模型提取。槽位模型可从 Chroma 查相似示例，攻略问答用的是另一个集合。拿到有效条件后，系统按天数推算返程日期，从 12306 取铁路班次，用高德和 RollingGo 补景点、餐厅和住宿数据。规划器沿着时间轴尝试交通、住宿和活动组合，超出预算或时间排不开的分支会回退。成功或部分满足时，Web 把 SSE 返回的结构化结果渲染成行程卡片，Flutter 继续读取文本响应。 [槽位提取](backend/app/agent/travel/services/slot_filler.py) · [规划器](backend/app/agent/travel/services/planner_engine.py) · [数据源](backend/app/agent/travel/data_source/data_sources.py)

## 我改了哪些地方

首先我参考原项目的架构和readme等内容自己复现了agent的相关框架并通过vibe coding和原项目的参考复现了原项目的成果。同时由于不习惯原项目flutter的安卓部分的开发和调试我又利用vibe coding实现了web端并与原有flutter端实现了基本一致的功能。在调试测试的过程中也增加了一部分自己的理解开发了一些新的功能（比如通过已有预算直接导入llm中生成计划...）。

我在原版规划器里加入了总预算和必去景点校验。景点没办法全部排入时，助手会给出预算内的备选，并说清哪些没排上。

我在复测时遇到过一个多日行程的 bug。景点排完后，规划器只会插入一小时自由活动，有时走不到下一餐的时间窗口，导致明明能排的行程被判为无解。把等待延长至下一个时间节点后，同一批 40 道固定题通过了 40 道，修复前是 26 道。40 道题中有 10 道预期无解，车次、景点和价格来自测试数据。 [复测报告](backend/evaluation/reports/20261121/RESULTS.md)

另两个改动是按路线和乘车日期缓存 12306 班次，以及用 SSE 把结果状态传到 Web。草稿条件缺了什么、哪些景点没排上、连接是否中断，都能在对话里看到。记账也加了事务和请求级去重，同一请求断线重发时可以取回已有结果。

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
frontend/               上游 Flutter 客户端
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

在 `.env` 里填 MySQL 连接参数和 JWT 密钥，`DB_PASSWORD` 必填。启动 MySQL 并创建 `DB_NAME` 对应的空库，再执行迁移。注册需要 SMTP 和 Redis，Redis 默认连接 `localhost:6379`。天地图给地图提供底图，高德用于景点和餐厅，RollingGo 用于查询住宿。 [配置模板](backend/.env.example)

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

回到 `backend` 终端，导入槽位示例和攻略文档，再启动 API。以后可以在 `backend/app/agent/data/` 追加按城市组织的 TXT 攻略或 PDF、CSV 文件，再运行攻略导入命令。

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

后端命令在 `backend` 目录运行。固定评测集有 150 条意图与槽位、40 道规划题和 50 条攻略问答。`--validate-only` 检查数据完整性，运行时可以关闭模型服务。完整评测需要本地模型，复现 LoRA 组还需要兼容的 adapter。 [评测脚本用法](backend/evaluation/README.md)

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
