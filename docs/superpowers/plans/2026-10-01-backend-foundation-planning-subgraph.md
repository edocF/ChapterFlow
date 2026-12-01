# ChapterFlow 后端基础与 Planning Subgraph 实施计划

> 历史计划，已停止执行（2026-11-29）：Graph、checkpoint 和 normalize_input 已随新方向清理；下面的任务与检查记录仅供追溯，不继续实施。当前方向见 [nanobot 底座设计](../specs/2026-11-29-nanobot-chapterflow-foundation-design.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Stop at every review gate and wait for user confirmation before continuing.

**Goal:** 完成 ChapterFlow 后端第一段可运行纵切：创建学习任务，按需暂停等待诊断回答，形成用户状态，生成或修订 Roadmap，并持久化一个明确的下一章 topic。

**Architecture:** FastAPI 只接收和校验请求；`LearningLoop` 负责启动或恢复 LangGraph；Planning Subgraph 由 `normalize_input → assess_learner → plan_roadmap` 三个节点组成。产品状态通过 SQLAlchemy 异步 Adapter 写入 PostgreSQL，Graph 状态由 `AsyncPostgresSaver` 单独保存。模型能力先放在可替换 Interface 后面，默认测试只使用 Fake Planning Model，不在本阶段绑定具体模型供应商。

**Tech Stack:** Python 3.12、FastAPI、Pydantic 2、LangGraph、LangChain Core、SQLAlchemy 2 Async、Psycopg 3、Alembic、PostgreSQL、pytest、pytest-asyncio、HTTPX、Ruff、Pyright。

**Spec:** `docs/design/backend-design.md`

> 目录与 Repository 接口已于 2026-10-14 按后端包重构同步。Task 4 checkpoint 于 2026-10-16 完成；原 Task 1–3 的能力保留，后续任务使用本文件的新路径。当前尚未实现业务 Graph 和学习任务 API。

## Global Constraints

- 本计划只完成后端基础、PostgreSQL、Planning Subgraph 和对应 API 纵切。
- 不实现 ChapterWriter、`WriterInput`、Tavily、Pexels、Chapter Package 生命周期或前端接线。
- `assess_learner` 只能写用户状态与证据；不能写 Roadmap 或选择章节 topic。
- `plan_roadmap` 是 Roadmap 的唯一写入口，并负责输出明确的 `next_chapter_topic`。
- Graph State 只保存当前运行字段与持久化对象 ID，不复制完整业务历史。
- 产品表与 LangGraph checkpoint 共用 PostgreSQL 实例，但连接装配、表所有权和迁移职责分开。
- 默认测试不访问真实模型；所有模型结果使用可注入 Fake，真实模型 Adapter 留到后续计划。
- 本阶段不冻结 ChapterWriter 输入字段；任何 `WriterInput`、Context 裁剪或上一章连续性结构都不得顺手加入。
- 仓库已初始化，已完成阶段通过 Git 提交保存；每个任务以测试、类型检查和迁移检查作为完成证据。
- 实施分三段，每到 Review Gate 必须停止并让用户确认，不连续实现后续段落。

## Review Focus

- Planning Subgraph 的责任是否真的拆开，而不是把判断和规划重新塞回一个大节点。
- 诊断问题能否通过 LangGraph interrupt 暂停，并使用同一 `thread_id` 恢复。
- Roadmap 是否只有一个写入位置，且每个 `ready` 结果一定带非空 topic。
- 产品 Repository 是否没有泄漏 SQLAlchemy Session、数据库连接或 checkpoint 类型。
- 相同输入 ID 和学习事件 ID 是否幂等，不会重复生成证据或版本。
- 暂未选择模型供应商时，领域层和 Graph 是否仍可被 Fake 稳定测试。

---

## 本计划完成后的边界

```text
POST 创建学习任务
        │
        ▼
Planning Subgraph
  normalize_input
        │
  assess_learner ── 信息不足 ── interrupt ── 等待诊断回答
        │                                  │
        └──────────────────────────────────┘
        │ 信息足够
        ▼
  plan_roadmap
        │
        ▼
持久化 learner state + roadmap version + next chapter topic
        │
        ▼
返回 planning.ready / planning.complete / planning.failed
```

到这里停止。下一份计划才设计 ChapterWriter 输入协议和 ReAct 写章实现。

## 文件结构

```text
backend/
├── pyproject.toml
├── alembic.ini
├── README.md
├── .env.example
├── migrations/                       # 只管理产品表
├── src/chapterflow/
│   ├── main.py                       # FastAPI 装配入口
│   ├── config.py
│   ├── api/
│   │   ├── schemas/
│   │   │   ├── learning_tasks.py
│   │   │   ├── messages.py
│   │   │   └── learning_events.py
│   │   ├── dependencies.py           # 待实现
│   │   ├── errors.py                 # 待实现：HTTP 错误映射
│   │   └── routes/                   # 待实现
│   ├── domain/
│   │   ├── base.py
│   │   ├── enums.py
│   │   ├── evidence.py
│   │   ├── learner_states.py
│   │   ├── roadmaps.py
│   │   └── planning.py
│   ├── db/
│   │   ├── base.py
│   │   ├── session.py
│   │   ├── models/
│   │   │   ├── learning_tasks.py
│   │   │   ├── messages.py
│   │   │   ├── learning_events.py
│   │   │   ├── learner_states.py
│   │   │   └── roadmaps.py
│   │   ├── repositories/
│   │   │   ├── errors.py
│   │   │   └── learning.py
│   │   └── checkpoint.py             # 独立连接与表所有权
│   ├── agents/                       # 待实现
│   │   ├── core_loop/
│   │   │   ├── graph.py
│   │   │   ├── state.py
│   │   │   ├── context.py
│   │   │   ├── module.py
│   │   │   ├── planning/
│   │   │   │   ├── graph.py
│   │   │   │   ├── state.py
│   │   │   │   ├── model.py
│   │   │   │   └── nodes/
│   │   │   └── nodes/
│   │   └── chapter_writer/
│   │       ├── agent.py
│   │       ├── module.py
│   │       ├── context.py
│   │       ├── schemas.py
│   │       ├── prompts.py
│   │       └── tools/
│   ├── services/                     # 有跨入口业务调用时再实现
│   ├── integrations/                 # 待实现：模型、Tavily、Pexels
│   └── observability/                # 待实现：结构化运行日志
└── tests/
    ├── architecture/
    ├── contract/
    ├── unit/
    │   ├── domain/
    │   └── db/
    ├── integration/
    └── fakes/
```

当前已经实现 `main.py`、`config.py`、`api/schemas`、`domain`、`db/models`、`db/repositories` 和连接工厂。图中标注待实现的文件和目录仅表示规划归属，有实际实现时再创建。

HTTP 模型使用 Request/Response 命名，数据库查询直接返回 Entity；领域模型表达学习概念与 JSONB 内部结构。Graph State、Agent Context 与模型结构化输出归对应 Agent 包所有，Agent 不使用 HTTP Response 作为内部上下文。

根目录 `contracts/` 继续保存前后端共享 JSON Schema。后端结构以 [包结构设计](../../design/2026-10-11-backend-package-structure.md) 为准。

## 第一段：工程基础与 PostgreSQL

### Task 1：建立独立 Python 后端工程

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/.env.example`
- Create: `backend/README.md`
- Create: `backend/src/chapterflow/__init__.py`
- Create: `backend/src/chapterflow/config.py`
- Create: `backend/src/chapterflow/main.py`
- Create: `backend/tests/unit/test_config.py`
- Create: `backend/tests/integration/test_health.py`

**Interfaces:**
- `Settings` 读取 `DATABASE_URL`、`CHECKPOINT_DATABASE_URL`、`LOG_LEVEL`、`APP_ENV`。
- `create_app(settings: Settings | None = None) -> FastAPI`，不得在 import 时连接数据库。
- `GET /health` 只证明 HTTP 进程存活，不把数据库故障伪装成健康。
- 提供 `test`、`lint`、`typecheck` 的 README 命令。

- [x] **Step 1: 写配置和健康检查的失败测试**

断言缺失必要配置时错误信息包含字段名；注入测试配置后，`GET /health` 返回固定产品状态，而不是触发数据库或模型调用。

- [x] **Step 2: 运行测试并确认因模块不存在而失败**

Run from `backend/`:

```powershell
python -m pytest tests/unit/test_config.py tests/integration/test_health.py -q
```

- [x] **Step 3: 建立最小工程和依赖**

在 `pyproject.toml` 中声明运行依赖与 dev 依赖；使用 `src/` layout，启用 Ruff 与 Pyright 严格配置。不要创建 ChapterWriter 目录或空占位实现。

- [x] **Step 4: 建立项目内 Conda 环境并安装**

Run from `backend/`:

```powershell
conda create --prefix .\.conda python=3.12 pip -y
.\.conda\python.exe -m pip install -e ".[dev]"
```

- [x] **Step 5: 运行本任务验证**

```powershell
.\.conda\python.exe -m pytest tests/unit/test_config.py tests/integration/test_health.py -q
.\.conda\python.exe -m ruff check src tests
.\.conda\python.exe -m pyright src
```

Expected: 测试、Lint 和类型检查全部通过。

### Task 2：冻结第一批共享协议与领域类型

**Files:**
- Create: `contracts/start-learning-task.schema.json`
- Create: `contracts/user-message.schema.json`
- Create: `contracts/learning-event.schema.json`
- Create: `backend/src/chapterflow/api/schemas/learning_events.py`
- Create: `backend/src/chapterflow/api/schemas/learning_tasks.py`
- Create: `backend/src/chapterflow/api/schemas/messages.py`
- Create: `backend/src/chapterflow/domain/enums.py`
- Create: `backend/src/chapterflow/domain/evidence.py`
- Create: `backend/src/chapterflow/domain/learner_states.py`
- Create: `backend/src/chapterflow/domain/roadmaps.py`
- Create: `backend/src/chapterflow/domain/planning.py`
- Create: `backend/tests/contract/test_shared_input_contracts.py`
- Create: `backend/tests/unit/domain/test_models.py`

**Interfaces:**
- `StartLearningTaskRequest(topic, learning_goal, learner_message?, input_id)` 创建学习任务。
- `UserMessageRequest(message_id, reply_to_message_id?, content)` 承载 Agent 对话，不使用 `diagnostic_answer` 表单。
- `LearningEventBatchRequest(input_id, events)` 承载章节内已发生的学习事实；`learning_task_id` 只来自 URL 路径。
- `answer_changed` 和 `answer_evaluated` 只属于前端页面状态，不进入共享 `LearningEvent`。
- `LearnerState` 支持 Markdown 总结和结构化能力项。
- `Roadmap`、`RoadmapNode`、`Evidence`、`PlanningResult` 均为纯领域类型，不导入 FastAPI、SQLAlchemy 或 LangGraph。
- `PlanningResult.status` 只能是 `ready | complete | failed`；`ready` 必须校验非空 `next_chapter_topic`。

- [x] **Step 1: 写协议一致性和领域不变量的失败测试**

覆盖前端样例事件可被 Python 模型解析、未知事件类型失败、重复或空 Roadmap topic 失败、`ready` 缺少 topic 失败。

- [x] **Step 2: 运行测试并确认失败**

```powershell
.\.conda\python.exe -m pytest tests/contract/test_shared_input_contracts.py tests/unit/domain/test_models.py -q
```

- [x] **Step 3: 编写 JSON Schema 与 Pydantic/领域模型**

JSON Schema 是 `LearningEvent` 的语言无关事实来源；Python 模型验证同一字段集合。不要在本任务迁移 Chapter Package Schema，也不要定义 `WriterInput`。

- [x] **Step 4: 运行本任务验证**

```powershell
.\.conda\python.exe -m pytest tests/contract tests/unit/domain -q
.\.conda\python.exe -m pyright src
```

Expected: 前端现有事件样例通过，领域不变量由构造时校验保证。

### Task 3：建立产品数据表与 Repository seam

**Files:**
- Create: `backend/alembic.ini`
- Create: `backend/migrations/env.py`
- Create: `backend/migrations/versions/0001_create_planning_tables.py`
- Create: `backend/src/chapterflow/db/repositories/errors.py`
- Create: `backend/src/chapterflow/db/base.py`
- Create: `backend/src/chapterflow/db/models/learning_tasks.py`
- Create: `backend/src/chapterflow/db/models/messages.py`
- Create: `backend/src/chapterflow/db/models/learning_events.py`
- Create: `backend/src/chapterflow/db/models/learner_states.py`
- Create: `backend/src/chapterflow/db/models/roadmaps.py`
- Create: `backend/src/chapterflow/db/session.py`
- Create: `backend/src/chapterflow/db/repositories/learning.py`
- Create: `backend/tests/fakes/repositories.py`
- Create: `backend/tests/integration/persistence/test_postgres_repository.py`

**Interfaces:**
- `LearningRepository` 直接接收现有 Request 或领域模型，返回 ORM Entity，不暴露 Session：
  - `create_task(task_id, request)`，同时保存请求原文，不把服务端生成的 `task_id` 塞入 intake payload；
  - `get_task(task_id)`
  - `get_latest_learner_state(task_id)`
  - `get_evidence_batch(learner_state_id)`
  - `get_latest_roadmap(task_id)`
  - `get_roadmap_version(task_id, version)`
  - `append_user_message(task_id, message)`
  - `append_learning_events(task_id, batch)`
  - `append_learner_state(...)`
  - `append_roadmap_version(...)`
  - `claim_run(task_id, run_id, expected_version)`
  - `finish_run(task_id, run_id, status)`
- 首次 migration 创建 `learning_tasks`、`task_intakes`、`user_messages`、`learner_states`、`roadmap_versions`、`learning_event_batches`、`learning_events`、`evidence_batches`。
- `chapters` 表留到 Chapter Package 协议计划，避免现在冻结错误字段。
- `input_id`、`event_id` 建唯一约束；Roadmap 和 LearnerState 使用递增版本。
- 行锁只存在于 `claim_run` 等短事务；Repository 返回后不能留下开启的事务。

- [x] **Step 1: 写 Fake Repository 契约测试和 PostgreSQL 集成测试**

用同一组行为断言验证 Fake 与 PostgreSQL Adapter：重复 `input_id` 只保存一次；版本冲突返回领域错误；Roadmap 新版本不会覆盖旧版本。

- [x] **Step 2: 运行测试并确认失败**

```powershell
.\.conda\python.exe -m pytest tests/integration/persistence/test_postgres_repository.py -q
```

- [x] **Step 3: 检查现有 PostgreSQL 16 容器并执行 migration**

```powershell
docker ps --filter "ancestor=postgres:16"
.\.conda\python.exe -m alembic upgrade head
```

使用用户现有的 PostgreSQL 16 Docker 实例：`localhost:5432/mydb`。项目不创建或管理第二个 PostgreSQL 容器；共享开发库的测试只执行向前迁移，不自动删除 Schema。

- [x] **Step 4: 实现领域 Repository Interface 与 PostgreSQL Adapter**

使用 SQLAlchemy 2 async engine 和短生命周期 session。`LearningRepository` 是具体实现，直接返回 `db/models` 下的 Entity；测试 fake 返回相同 Entity 类型，不为 fake 增加生产 Protocol 或返回包装。组合 Context 由 Graph/业务调用方完成；集成测试通过环境变量指向测试数据库。

- [x] **Step 5: 运行 migration 与 Repository 验证**

```powershell
.\.conda\python.exe -m alembic upgrade head
.\.conda\python.exe -m pytest tests/integration/persistence -q
```

Expected: migration 可安全前进到 head；Repository 行为测试通过。回退只在独立测试库人工验证，不在共享开发库自动执行。

### Task 4：接入独立 LangGraph checkpoint

**Files:**
- Create: `backend/src/chapterflow/db/checkpoint.py`
- Create: `backend/tests/integration/persistence/test_checkpoint.py`
- Create: `backend/tests/unit/db/test_checkpoint.py`
- Modify: `backend/src/chapterflow/main.py`
- Modify: `backend/src/chapterflow/config.py`
- Modify: `backend/migrations/env.py`
- Modify: `backend/.env.example`
- Modify: `backend/tests/integration/test_health.py`
- Modify: `backend/tests/unit/test_config.py`

**Interfaces:**
- `CheckpointProvider` 负责初始化并提供 `AsyncPostgresSaver`。
- checkpoint 使用独立连接配置；可以与产品库同 URL，但不能复用 SQLAlchemy Session。
- Graph 的 `thread_id` 固定使用 `task_id`；`run_id` 是一次执行标识，不能替代恢复键。
- Checkpointer 自己管理其表；Alembic metadata 不包含 checkpoint 表。

- [x] **Step 1: 写 checkpoint 保存与恢复的失败测试**

构造最小 LangGraph，在相同 `thread_id` 下写入状态后新建 Graph 实例，断言可以从 PostgreSQL 恢复。

- [x] **Step 2: 实现 CheckpointProvider**

连接初始化、setup 和关闭都由 FastAPI lifespan 管理；测试使用独立 schema 或独立测试数据库，避免污染产品表断言。

- [x] **Step 3: 运行本段全部验证**

```powershell
.\.conda\python.exe -m pytest tests/unit tests/contract tests/integration/persistence -q
.\.conda\python.exe -m ruff check src tests
.\.conda\python.exe -m pyright src
```

Expected: 产品数据和 Graph checkpoint 都能在进程对象重建后恢复，且互不依赖。

**Task 4 完成记录（2026-10-16）：** 新增 `CheckpointProvider.open()`，由 FastAPI lifespan 创建、初始化和关闭 `AsyncPostgresSaver` 原生连接，默认使用 `chapterflow_checkpoints` Schema，新增 `CHECKPOINT_SCHEMA` 配置。产品 Alembic 用 Schema 过滤排除 checkpoint 和其他应用的表。真实数据库验证中断恢复、更换 `run_id` 后恢复同一任务、不同任务隔离、重复 setup、启动数据库不可用、调用或 setup 失败时关闭连接，以及 checkpoint 表不触发产品迁移变更。`/health` 单独验证请求不访问数据库，lifespan 另有真实数据库测试。全量后端测试 59 项通过；Ruff、Pyright、Alembic 和依赖检查通过。

checkpoint 测试使用随机的独立 Schema，并仅清理本次创建的 Schema；不在共享开发库执行产品 migration downgrade。Windows 上沿用 Selector 事件循环，开发启动使用 README 的 `--reload` 命令。应用启动要求 checkpoint 数据库可用；初始化失败不会暴露一个不能持久化的 checkpointer。下一阶段仍从 Review Gate A 后的 Task 5 开始。

独立审查未发现生产阻断问题。审查指出的迁移检查环境变量覆盖问题已修复：测试显式将 `DATABASE_URL` 指向所选测试库，并验证外部环境存在错误地址时也不会查错库。回归测试先复现连接错误，修正后 59 项全量测试通过。多实例并发迁移、连接池扩容及业务 Graph/API 恢复逻辑仍属于后续范围。

## Review Gate A：停止并确认基础层

交付给用户：

- 工程目录和依赖清单；
- migration 前进/回退结果；
- LearningRepository 与 checkpoint 恢复测试结果；
- 需要用户确认的任何本地 PostgreSQL 配置差异。

未经确认，不进入 Planning Subgraph。

---

## 第二段：Planning Subgraph

### Task 5：实现确定性的输入归一化

**Files:**
- Create: `backend/src/chapterflow/agents/core_loop/state.py`
- Create: `backend/src/chapterflow/agents/core_loop/planning/state.py`
- Create: `backend/src/chapterflow/agents/core_loop/planning/nodes/normalize_input.py`
- Create: `backend/tests/unit/agents/core_loop/planning/test_normalize_input.py`

**Interfaces:**
- `LearningLoopState` 与确认设计中的字段一致，只保留 ID、当前输入、待回答问题、规划结果和错误。
- `PlanningState` 在子图内部额外保存归一化输入与诊断过程，但不得出现 Chapter Package 或 Writer Context。
- `normalize_input(state, repository) -> dict` 是确定性异步节点，不调用模型。
- 外层与子图共享 `processed_input_keys`，只保存来源类型与原始 ID；后续节点成功消费后才追加，归一化节点只读取。
- 已成功消费的输入重复提交返回 `is_duplicate=True`，不再次交给学习判断；仅原始事实已落库但还未分析的输入仍返回候选数据。
- 事件按 `event_id` 识别，即使换了批次 `input_id` 也不会重新进入候选输入；重复 ID 携带不同内容仍报冲突。

- [x] **Step 1: 写失败测试**

覆盖创建输入、Agent 对话消息、学习事件批次、重复输入和基础字段清洗；断言节点没有模型依赖。

- [x] **Step 2: 实现最小归一化逻辑**

本阶段完整实现创建输入和 Agent 对话消息的归一化；学习事件批次先形成证据输入，不在此节点修改 Roadmap。

- [x] **Step 3: 运行本任务验证**

```powershell
.\.conda\python.exe -m pytest tests/unit/agents/core_loop/planning/test_normalize_input.py -q
```

**Task 5 完成记录：** 新增 `LearningLoopState`、`PlanningState` 与 `normalize_input`；复用现有 Request 校验与 Repository，不增加传输协议、Repository 包装或生产 Protocol。输出为 JSON 可序列化的待消费 payload、来源和输入键。创建重试返回原任务 ID；自然语言回答保留原消息 ID；事件先统一时区为 UTC，去除批次内相同重复项，拒绝冲突重复项，并过滤已消费事件。不猜测无时区事件的时间，直接在写库前报错。成功标记交给下游处理节点，当前不生成 Evidence 或掌握结论，不写 Roadmap。14 项单元测试（含真实 LangGraph 父子图与 checkpoint 标记传递）和 2 项 PostgreSQL 集成测试通过，全量后端 75 项通过，Ruff、Pyright、Alembic 和依赖检查通过。

后续 Task 6/7 必须在成功消费时更新 `processed_input_keys`，失败时不得追加；组装 Graph 时需根据 `is_duplicate` 跳过重复判断。仅持久化成功不能作为消费完成依据。题目评分依赖尚未定义的题目配置，本阶段只保留答案等原始事实，不伪造评分。

### Task 6：实现用户状态判断与 interrupt/resume

**Files:**
- Create: `backend/src/chapterflow/agents/core_loop/planning/model.py`
- Create: `backend/src/chapterflow/agents/core_loop/planning/nodes/assess_learner.py`
- Create: `backend/tests/fakes/planning_model.py`
- Create: `backend/tests/unit/agents/core_loop/planning/test_assess_learner.py`

**Interfaces:**
- `PlanningModel` 分为两个明确方法：`assess_learner(...)` 与 `plan_roadmap(...)`，避免一个万能 `invoke(dict)`。
- `AssessmentDecision` 只有两种结果：
  - `needs_more_information` + 1–3 个诊断问题；
  - `assessed` + 新的 `LearnerState` 和证据。
- `assess_learner` 信息不足时调用 LangGraph `interrupt`；恢复后仍回到同一节点完成判断。
- 节点只能调用 `append_learner_state`，类型和测试都不提供 Roadmap 写方法。

- [ ] **Step 1: 写节点边界和中断恢复的失败测试**

断言 Fake 第一次要求提问时 Graph 中断；传入 `Command(resume=...)` 后生成 LearnerState；测试 double 若尝试写 Roadmap 应直接失败。

- [ ] **Step 2: 实现 PlanningModel Protocol、Fake 与节点**

Fake 通过预置决策队列工作，不能在测试中调用真实网络。诊断问题必须有稳定 ID，便于恢复后匹配答案。

- [ ] **Step 3: 运行本任务验证**

```powershell
.\.conda\python.exe -m pytest tests/unit/agents/core_loop/planning/test_assess_learner.py -q
```

### Task 7：实现 Roadmap 唯一写节点与 Planning Graph

**Files:**
- Create: `backend/src/chapterflow/agents/core_loop/planning/nodes/plan_roadmap.py`
- Create: `backend/src/chapterflow/agents/core_loop/planning/graph.py`
- Create: `backend/tests/unit/agents/core_loop/planning/test_plan_roadmap.py`
- Create: `backend/tests/integration/agents/core_loop/test_planning_graph.py`

**Interfaces:**
- `plan_roadmap` 接收最新 LearnerState、旧 Roadmap（可空）和归一化证据。
- 初始运行创建 Roadmap v1；后续运行只追加新版本，不原地覆盖。
- `ready` 必须选择一个 Roadmap 节点并复制其明确 topic 到 `next_chapter_topic`。
- `complete` 只能由该节点产生；`failed` 必须有结构化错误，但不能伪造 Roadmap。
- `build_planning_graph(deps, checkpointer)` 返回已编译子图，不读取全局单例。

- [ ] **Step 1: 写 Roadmap 单写入与结果不变量的失败测试**

覆盖首次生成、基于已有 Roadmap 修订、课程完成、空 topic 拒绝、Repository 写入失败和相同输入幂等。

- [ ] **Step 2: 实现 `plan_roadmap` 和子图连边**

图只包含三个节点与一条诊断恢复路径。不要加入 ChapterWriter、搜索工具、额外审查 Agent 或隐藏 workflow。

- [ ] **Step 3: 运行 PostgreSQL checkpoint 集成测试**

测试真实流程：初次调用在诊断处 interrupt；销毁并重建 Graph；使用同一 `task_id/thread_id` 恢复；最终得到持久化 Roadmap v1 和非空 topic。

- [ ] **Step 4: 运行本段全部验证**

```powershell
.\.conda\python.exe -m pytest tests/unit/agents/core_loop/planning tests/integration/agents/core_loop/test_planning_graph.py -q
.\.conda\python.exe -m ruff check src tests
.\.conda\python.exe -m pyright src
```

Expected: interrupt/resume、Roadmap 版本化和三种 PlanningResult 路径全部通过。

## Review Gate B：停止并确认 Planning 行为

交付给用户：

- 三节点图和实际状态迁移示例；
- 一次诊断 interrupt/resume 的测试输出；
- LearnerState、Roadmap v1 与 `next_chapter_topic` 的样例；
- 确认没有出现 `WriterInput` 或 ChapterWriter 实现。

未经确认，不进入 API 纵切。

---

## 第三段：API 纵切与可观测状态

### Task 8：装配 LearningLoop、结构化观察器与任务 API

**Files:**
- Create: `backend/src/chapterflow/agents/core_loop/module.py`
- Create: `backend/src/chapterflow/observability/observer.py`
- Create: `backend/src/chapterflow/observability/structured_log.py`
- Create: `backend/src/chapterflow/api/dependencies.py`
- Create: `backend/src/chapterflow/api/errors.py`
- Create: `backend/src/chapterflow/api/routes/learning_tasks.py`
- Modify: `backend/src/chapterflow/main.py`
- Create: `backend/tests/integration/api/test_learning_tasks.py`

**Interfaces:**
- `LearningLoop.start_task(request) -> RunHandle`。
- `LearningLoop.send_message(task_id, message) -> RunHandle`。
- `LearningLoop.record_events(task_id, event_batch) -> RunHandle`。
- `POST /v1/learning-tasks` 创建任务并启动 Planning。
- `POST /v1/learning-tasks/{task_id}/messages` 接收 Agent 对话消息。
- `POST /v1/learning-tasks/{task_id}/events` 接收章节学习事件批次。
- `GET /v1/learning-tasks/{task_id}` 返回产品状态、待回答问题、Roadmap 摘要和下一章 topic，不读取 checkpoint 作为产品数据。
- `RunObserver.record(event)` 只记录 ID、阶段、耗时、结果和错误类型，不记录完整用户回答或模型私有推理。

- [ ] **Step 1: 写 API 失败测试**

覆盖创建任务、返回判断问题、发送回答消息、查询 ready 状态、重复 input、任务不存在和并发运行冲突。

- [ ] **Step 2: 实现进程内受管理运行**

API 只调用 `LearningLoop`。`LearningLoop` 通过 Repository 短事务认领运行权，在模型/Graph 执行期间不持有数据库事务，并在结束时更新状态。

- [ ] **Step 3: 实现错误映射和结构化观察器**

领域错误统一映射为稳定错误码；日志只包含设计允许的字段。不得引入 Langfuse SDK。

- [ ] **Step 4: 运行本任务验证**

```powershell
.\.conda\python.exe -m pytest tests/integration/api/test_learning_tasks.py -q
```

### Task 9：完成第一段端到端验收

**Files:**
- Create: `backend/tests/integration/test_planning_vertical_slice.py`
- Modify: `backend/README.md`

**Acceptance Flow:**

```text
创建任务
→ 返回 run handle
→ 后台运行到 diagnostic interrupt
→ 查询任务可看到 diagnostic_required 和 pending questions
→ 用户通过 Agent 对话回答判断问题
→ Planning Graph 从 checkpoint 恢复
→ 持久化 LearnerState v1
→ 持久化 Roadmap v1
→ 任务状态变为 planning_ready
→ 查询结果包含非空 next_chapter_topic
→ 重复提交同一 input_id 不新增版本
```

- [ ] **Step 1: 写完整纵切测试并先确认失败**

纵切使用真实 FastAPI、真实 PostgreSQL、真实 checkpoint、Fake Planning Model；不访问真实模型或外部搜索。

- [ ] **Step 2: 只修复装配问题直到纵切通过**

不得借机实现 ChapterWriter、SSE 或其他输入类型。发现协议缺口时先记录到下一阶段清单，不扩大当前边界。

- [ ] **Step 3: 运行最终验证**

```powershell
.\.conda\python.exe -m pytest -q
.\.conda\python.exe -m ruff check src tests
.\.conda\python.exe -m pyright src
.\.conda\python.exe -m alembic current
```

Expected:

- 默认测试全部通过；
- `alembic current` 显示 head；
- 从 API 创建到 `next_chapter_topic` 的纵切稳定通过；
- 无 ChapterWriter、Tavily、Pexels、Langfuse 或沙箱代码。

## Review Gate C：第一部分交付

第一部分完成后只汇报：

- 可运行的后端入口与启动方式；
- 数据库 migration 状态；
- Planning Graph 三条结果路径和诊断恢复证据；
- API 纵切测试结果；
- 下一部分必须先讨论的 `WriterInput` Spec 清单。

然后停止。下一部分建议单独建立：

1. ChapterWriter 输入协议 Spec；
2. ReAct Agent 与工具实现计划；
3. Chapter Package 生命周期和完整循环计划。

这三项不能在本计划执行过程中顺手实现。
