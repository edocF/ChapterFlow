# Backend Package and Model Refactor Implementation Plan

> 历史重构记录（2026-11-29 标记）：已实现的产品模型和存储保留；旧 Graph 相关目录已经删除，不按此计划重建。当前结构见 [后端说明](../../../README.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将现有后端重构为 Python 常见的 `api/schemas`、`domain`、`db/models`、`db/repositories` 结构，明确 HTTP Request/Response、领域模型和 SQLAlchemy ORM model 的归属，并让 Repository 直接返回 ORM model。

**Architecture:** FastAPI 与未来 Agent 是并列入口；HTTP schema 只描述传输格式，领域模型描述学习概念，数据库 model 映射 PostgreSQL。Repository 保留事务、幂等、版本和证据校验，但删除重复的 Repository Pydantic 包装模型；组合上下文留给未来 Agent 调用方。

**Tech Stack:** Python 3.12、FastAPI、Pydantic v2、SQLAlchemy 2 async、PostgreSQL 16、Alembic、pytest、Pyright、Ruff

**Spec:** `docs/design/2026-10-11-backend-package-structure.md`

## Global Constraints

- 不改变现有 PostgreSQL 表结构和 Alembic revision。
- 保留任务、消息、事件批次、状态、证据、路线图和运行锁的当前持久化行为。
- 不实现 FastAPI 学习任务路由、LangGraph 节点、Chapter Writer、独立 Competency 表或事件批次删除。
- 不创建 `dto.py`、`vo.py`、`RepositoryModel`、`StoredLearnerState`、`StoredRoadmapVersion` 或 `CreateTaskResult`。
- ORM 查询结果直接返回数据库 model；HTTP 输出按需转换为 `Response` schema。
- 不创建空目录和占位模块。

## Review Focus

- 相同创建请求使用新的 `task_id` 重试时仍返回首次创建的任务，不能产生重复任务。
- 相同 `input_id` 携带不同任务内容时仍抛出幂等冲突。
- Repository 返回的对象必须是 SQLAlchemy ORM model，而不是字段复制的 Pydantic 包装。
- Learner State 与 Roadmap 的最新版本查询必须保持版本顺序和空值语义。
- Alembic metadata 与现有 `0001` migration 必须无漂移。

---

## 目标文件结构

```text
backend/src/chapterflow/
├── api/schemas/
│   ├── learning_tasks.py
│   ├── messages.py
│   └── learning_events.py
├── domain/
│   ├── base.py
│   ├── enums.py
│   ├── evidence.py
│   ├── learner_states.py
│   ├── roadmaps.py
│   └── planning.py
└── db/
    ├── base.py
    ├── session.py
    ├── models/
    │   ├── learning_tasks.py
    │   ├── messages.py
    │   ├── learning_events.py
    │   ├── learner_states.py
    │   └── roadmaps.py
    └── repositories/
        ├── errors.py
        └── learning.py
```

### Task 1: 分离 HTTP schemas 与领域模型

**Files:**
- Create: `backend/src/chapterflow/api/schemas/learning_tasks.py`
- Create: `backend/src/chapterflow/api/schemas/messages.py`
- Create: `backend/src/chapterflow/api/schemas/learning_events.py`
- Create: `backend/src/chapterflow/domain/base.py`
- Create: `backend/src/chapterflow/domain/enums.py`
- Create: `backend/src/chapterflow/domain/evidence.py`
- Create: `backend/src/chapterflow/domain/learner_states.py`
- Create: `backend/src/chapterflow/domain/roadmaps.py`
- Create: `backend/src/chapterflow/domain/planning.py`
- Modify: `backend/tests/contract/test_shared_input_contracts.py`
- Move/modify: `backend/tests/unit/learning_model/test_models.py` → `backend/tests/unit/domain/test_models.py`

**Interfaces:**
- Produces: `StartLearningTaskRequest`, `LearningTaskResponse`, `UserMessageRequest`, `LearningEventBatchRequest` under `chapterflow.api.schemas`.
- Produces: existing `Evidence`, `LearnerState`, `Roadmap`, `PlanningResult` behavior under `chapterflow.domain`.

- [x] **Step 1: Write import and validation tests against the new modules**

  Update the contract and domain tests to import the renamed request schemas and split domain modules. Add a test that `LearningTaskResponse.model_validate(orm_like_object)` reads attributes and excludes persistence-only fields such as `active_run_id`.

- [x] **Step 2: Run the focused tests and verify RED**

  Run from `backend/`:

  ```powershell
  .\.conda\python.exe -m pytest tests/contract/test_shared_input_contracts.py tests/unit/domain/test_models.py -q
  ```

  Expected: collection fails because `chapterflow.api.schemas` and `chapterflow.domain` do not exist.

- [x] **Step 3: Move the existing Pydantic definitions with minimal renaming**

  Preserve all validation rules. Rename only transport classes:

  ```python
  StartLearningTaskRequest
  UserMessageInput -> UserMessageRequest
  LearningEventBatchInput -> LearningEventBatchRequest
  ```

  Add `LearningTaskResponse` with `ConfigDict(from_attributes=True)` and only frontend-facing task fields.

- [x] **Step 4: Run focused tests and verify GREEN**

  Expected: all focused tests pass.

### Task 2: Split SQLAlchemy ORM models and connection setup

**Files:**
- Create: `backend/src/chapterflow/db/base.py`
- Create: `backend/src/chapterflow/db/session.py`
- Create: `backend/src/chapterflow/db/models/learning_tasks.py`
- Create: `backend/src/chapterflow/db/models/messages.py`
- Create: `backend/src/chapterflow/db/models/learning_events.py`
- Create: `backend/src/chapterflow/db/models/learner_states.py`
- Create: `backend/src/chapterflow/db/models/roadmaps.py`
- Modify: `backend/migrations/env.py`
- Create: `backend/tests/unit/db/test_models.py`

**Interfaces:**
- Produces: SQLAlchemy models `LearningTask`, `TaskIntake`, `UserMessage`, `LearningEventBatch`, `LearningEvent`, `LearnerStateSnapshot`, `EvidenceBatch`, `RoadmapVersion`.
- Produces: `create_postgres_engine(url)` and `create_session_factory(engine)` in `chapterflow.db.session`.

- [x] **Step 1: Write ORM metadata tests against the new model modules**

  Assert the eight existing table names remain present in `Base.metadata`, each renamed class is mapped, and no class name ends in `Row`.

- [x] **Step 2: Run the ORM test and verify RED**

  Expected: import failure because `chapterflow.db` does not exist.

- [x] **Step 3: Move each existing SQLAlchemy mapping without changing columns or constraints**

  Rename Python classes only; keep schema name, table names, indexes, foreign keys and JSONB shapes unchanged. Update Alembic `target_metadata` imports.

- [x] **Step 4: Run ORM tests and Alembic drift check**

  ```powershell
  .\.conda\python.exe -m pytest tests/unit/db/test_models.py -q
  .\.conda\Scripts\alembic.exe check
  ```

  Expected: tests pass and Alembic reports no new upgrade operations.

**Task 2 实际结果：** 新 ORM 测试 3 项通过，后端全量测试 34 项通过，Ruff 和 Pyright 通过，Alembic 无表结构漂移。执行 Alembic 前需设置本机 `DATABASE_URL`。旧 `persistence.models` 与 `persistence.postgres` 暂时转发到新包；回归发现改名影响事件插入顺序，已在原事务内先 flush 批次，再写事件。pytest 使用 importlib 模式避免不同目录下同名测试模块冲突。

### Task 3: Make the PostgreSQL Repository entity-first

**Files:**
- Create: `backend/src/chapterflow/db/repositories/errors.py`
- Create: `backend/src/chapterflow/db/repositories/learning.py`
- Modify: `backend/tests/integration/persistence/test_postgres_repository.py`
- Modify: `backend/tests/fakes/repositories.py`
- Move/modify: `backend/tests/unit/learning_model/test_product_repository.py` → `backend/tests/unit/db/test_learning_repository.py`

**Interfaces:**
- Consumes: API request schemas from Task 1, domain models from Task 1, ORM models and session factory from Task 2.
- Produces: concrete `LearningRepository` with these public methods:

  ```python
  async def create_task(task_id: UUID, request: StartLearningTaskRequest) -> LearningTask
  async def get_task(task_id: UUID) -> LearningTask
  async def append_user_message(task_id: UUID, message: UserMessageRequest) -> bool
  async def append_learning_events(task_id: UUID, batch: LearningEventBatchRequest) -> int
  async def append_learner_state(task_id: UUID, state: LearnerState, evidence: tuple[Evidence, ...]) -> LearnerStateSnapshot
  async def get_latest_learner_state(task_id: UUID) -> LearnerStateSnapshot | None
  async def get_evidence_batch(learner_state_id: UUID) -> EvidenceBatch | None
  async def append_roadmap_version(task_id: UUID, roadmap: Roadmap) -> RoadmapVersion
  async def get_latest_roadmap(task_id: UUID) -> RoadmapVersion | None
  async def get_roadmap_version(task_id: UUID, version: int) -> RoadmapVersion
  async def claim_run(task_id: UUID, run_id: UUID, expected_version: int) -> LearningTask
  async def finish_run(task_id: UUID, run_id: UUID, status: TaskStatus) -> LearningTask
  ```

- [x] **Step 1: Rewrite unit and integration expectations for direct ORM returns**

  Remove assertions against `.task`, `.created`, `.state`, `.evidence` and `.roadmap` wrappers. Assert ORM types and columns directly. Add tests for latest-state/latest-roadmap queries and explicit evidence lookup.

- [x] **Step 2: Run Repository tests and verify RED**

  Expected: imports or return-type assertions fail because the entity-first Repository does not exist.

- [x] **Step 3: Move errors and implement `LearningRepository` using the new models**

  Preserve transaction scopes and concurrency handling. `create_task` stores only the HTTP request payload in `TaskIntake.payload`; replaying the same request with a newly generated `task_id` returns the originally persisted `LearningTask`.

- [x] **Step 4: Adapt the in-memory fake to the same observable behavior**

  The fake may use simple in-memory records but must return the same ORM model classes. Do not create production Protocol or Repository Pydantic models solely for the fake.

- [x] **Step 5: Run unit and PostgreSQL integration tests**

  ```powershell
  .\.conda\python.exe -m pytest tests/unit/db/test_learning_repository.py -q
  .\.conda\python.exe -m pytest tests/integration/persistence/test_postgres_repository.py -q
  ```

  Expected: both suites pass against the local PostgreSQL container.

**Task 3 实际结果：** 新 `LearningRepository` 直接接收现有 Request 与领域模型，直接返回 ORM Entity；任务、最新状态、证据批次与路线图分别查询。相同创建请求即使重试时使用新的 `task_id`，也返回第一次创建的任务；`TaskIntake.payload` 只存请求字段。fake 返回同一组 Entity 类型。定向测试 21 项通过，全量测试 44 项通过，Ruff、Pyright 与 Alembic 检查通过。旧包保留到 Task 4 清理，新 Repository 和相关测试已不引用它们。

### Task 4: Remove legacy packages and align documentation

**Files:**
- Delete: `backend/src/chapterflow/contracts/`
- Delete: `backend/src/chapterflow/learning_model/`
- Delete: `backend/src/chapterflow/persistence/`
- Delete: obsolete tests under `backend/tests/unit/learning_model/`
- Modify: `backend/README.md`
- Modify: `docs/design/backend-design.md`
- Modify: `docs/superpowers/plans/2026-10-01-backend-foundation-planning-subgraph.md`
- Create: `backend/tests/architecture/test_package_structure.py`

**Interfaces:**
- Consumes: all new modules from Tasks 1–3.
- Produces: one discoverable package structure with no legacy import paths.

- [x] **Step 1: Add an architecture test for ownership and forbidden legacy imports**

  Assert HTTP schemas live under `api.schemas`, ORM classes live under `db.models`, domain models live under `domain`, and source files no longer import `chapterflow.contracts`, `chapterflow.learning_model` or `chapterflow.persistence`.

- [x] **Step 2: Run the architecture test and verify RED**

  Expected: failure while legacy packages and imports remain.

- [x] **Step 3: Update remaining imports, documentation and future task paths, then delete legacy modules**

  Keep the design document's future `agents/` and `services/` directories conceptual until they gain real code.

- [x] **Step 4: Run full verification**

  ```powershell
  .\.conda\python.exe -m pytest -q
  .\.conda\Scripts\ruff.exe check src tests migrations
  .\.conda\Scripts\pyright.exe
  .\.conda\Scripts\alembic.exe check
  .\.conda\python.exe -m pip check
  ```

  Expected: all tests pass, Ruff is clean, Pyright reports zero errors, Alembic has no drift, and dependencies are consistent.

**Task 4 实际结果：** 已删除旧 `contracts`、`learning_model`、`persistence` 后端包及临时兼容测试；根目录共享 JSON Schema 保留。新增架构检查验证模型归属、旧包不可导入和源码无旧路径依赖。README、总体设计和后续实施计划同步新路径，并区分已实现基础与待实现 Agent/Graph。独立审查补充旧 intake 重放兼容测试后，全量测试 47 项通过，Ruff、Pyright、Alembic 与 pip 依赖一致性检查通过。

## Self-Review

- Spec coverage: HTTP schemas、领域模型、ORM model、Repository 返回类型和未来 Agent 归属均有对应任务。
- Type consistency: Repository 全程返回 Task 2 定义的 ORM model；领域输入来自 Task 1。
- Scope: 未引入 Graph、Agent、API route、Competency 表或事件批次改造。
- Main risk: entity-first Repository 会改变测试读取方式，因此先固定 ORM 返回契约，再删除旧包装。

## 最终审查与执行记录

四个任务均已完成，独立只读审查范围为 `038114d..ab4e40e`。审查没有 Critical 问题，发现的 Important 问题已通过一轮修复与回归验证处理：

- 旧版 `TaskIntake.payload` 含服务端 `task_id`，新版保存请求字段。直接比较会把旧数据的正常重试误判为冲突。现支持请求字段完全相同的两种已知格式；旧格式的 `task_id` 必须与 intake 关联任务一致。不同目标等内容仍然拒绝重放。真实 PostgreSQL 测试先确认失败，修复后通过，并重新运行完整测试、静态检查、迁移检查和依赖检查。
- Minor 暂缓：测试 fake 保存可变 Request 原引用，并返回学习状态、路线图和证据的内部 Entity 引用。调用方修改这些对象时，fake 与真实数据库的对象隔离行为不同。后续测试扩展时可对 Request 和 Entity 列值做深拷贝，当前生产 Repository 不受影响。

执行中的决定：

- 按用户分阶段实现的要求，在现有功能分支逐步提交，没有额外创建工作树。代价是阶段改动共享当前检出目录。
- 迁移期间旧路径临时转发到新模型，最终统一删除；不长期保留两套模型。
- PostgreSQL 验证使用项目已确认的本机数据库；Alembic 显式设置 `DATABASE_URL`。若环境改变，需要重新核对连接目标。
- pytest 使用 importlib 模式，避免不同测试目录下的同名模块冲突；Ruff 检查 `src`、`tests`、`migrations`，排除项目内 Conda 安装库。
- 同一事务内先 flush 事件批次再写事件，避免插入顺序依赖 Entity 类名。代价是新批次增加一次数据库往返。
- 本次不实现 Graph、checkpoint、学习任务 API 或 ChapterWriter，也不扩张现有事件输入约束。这些能力仍由后续相应计划完成。

改动保留在现有功能分支；本轮未执行合并或推送。用户的 `.vscode` 文件未纳入提交。
