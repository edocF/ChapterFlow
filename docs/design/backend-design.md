# ChapterFlow 后端 MVP 设计

> 历史设计。ChapterFlow 现以逐章生成高质量教程为目标。本文涉及选择题、掌握度和自适应续章的设计属于早期方案。以[现行产品方向](../chapterflow-overview.md)为准。

**状态：** 历史设计。当前直接使用 AgentBase Harness 与 Gateway；本文件中的产品 Graph / Planning Subgraph 方案不再约束实现，AgentBase 自身使用 LangGraph 和 PostgreSQL checkpoint。当前代码见 [后端说明](../../README.md)，有效方案见 [底座设计](../superpowers/specs/2026-12-01-agentbase-foundation-design.md)。
**日期：** 2026-10-01  
**目录与持久化接口更新：** 2026-10-14，按已完成的后端包重构同步。

**范围：** Python 后端与核心学习 Loop；不包含 Langfuse、自建 Trace 平台、多 Agent、代码沙箱、音视频与生产部署。

## 1. 已确认的决定

- 后端使用 Python、FastAPI、LangGraph 与少量 LangChain 基础能力；
- FastAPI 只负责 HTTP、输入校验、鉴权位置和运行状态流，不承载学习决策；
- LangGraph 负责学习阶段、暂停恢复、循环和分支；
- Roadmap 的首次生成和后续修订都由 Planning Subgraph 中的 `plan_roadmap` 负责；
- Planning Subgraph 必须在调用章节 Agent 前给出清晰的本章 topic；
- Chapter ReAct Agent 只负责搜集资料、组织内容、编写并校验 Chapter Package；
- Chapter ReAct Agent 不能修改用户学习状态、Roadmap 或决定课程是否完成；
- MVP 直接使用 PostgreSQL；Langfuse 和 OpenTelemetry 作为后续扩展；
- ChapterWriter 的完整输入协议暂不定义，后续使用独立 Spec 和 Ticket 设计；
- 前端与后端保持独立，通过根目录 `contracts/` 中的协议通信。

## 2. MVP 要证明什么

第一版只证明一条完整纵切能够稳定循环：

```text
输入 topic 与学习目标
→ 动态判断用户状态
→ 生成初始 Roadmap
→ 确定清晰的本章 topic
→ ReAct 编写合法 Chapter Package
→ 前端完成阅读和互动
→ 后端分析学习证据
→ 回到规划节点修订状态与 Roadmap
→ 进入下一章、暂停或完成
```

成功标准不是“一次生成一本书”，而是至少完成两轮章节循环，并证明第二章确实使用了第一章的反馈和学习证据。

## 3. 总体架构

```text
React 前端
    │  HTTP + SSE
    ▼
FastAPI
    │
    ▼
LearningLoop 模块（LangGraph）
    ├── Planning Subgraph
    │   ├── 输入与证据归一化
    │   ├── 用户状态判断
    │   └── Roadmap 规划
    ├── Context 组装
    ├── ChapterWriter 模块（ReAct）
    ├── 等待用户反馈
    └── 下一步路由
    │
    ├── LearningRepository ── PostgreSQL 产品表
    ├── LangGraph Checkpointer ── PostgreSQL checkpoint 表
    └── RunObserver ── MVP 结构化日志
```

LangChain 不拥有外层流程。它只提供模型接口、消息类型、工具定义和必要的回调适配。外层流程只有一份，以 LangGraph 为准。

## 4. 核心学习 Loop

```text
START / RESUME
      │
      ▼
planning_subgraph
      │
      ▼
     route
      ├── complete → COMPLETED
      ├── failed → FAILED
      └── ready
            │
            ▼
assemble_writer_context
              │
              ▼
write_chapter_react
      ├── request_replan → planning_subgraph
      └── finalized
              │
              ▼
publish_and_wait
      ├── interrupt：等待阅读与互动反馈
      ├── pause → PAUSED；resume 后回到当前章节
      └── feedback → planning_subgraph
```

### 4.1 Planning Subgraph

规划部分是一个独立子图，对主 Graph 只暴露一个 Interface：接收当前任务与新增输入；它可以在内部等待诊断回答，完成后只返回 `ready`、`complete` 或 `failed`。

```text
normalize_input
      │
      ▼
assess_learner
      ├── 信息不足 → interrupt → 等待回答 → assess_learner
      └── 信息足够
              │
              ▼
        plan_roadmap
              │
              ▼
        planning_result
```

#### `normalize_input`

这是确定性节点，不调用模型。它把诊断回答、互动事件、章节反馈和恢复指令归一化为规划子图可消费的输入，并执行事件去重与基础评分结果整理。

当前已实现创建请求、自然语言对话消息和学习事件批次的归一化；直接复用现有 Request 校验，不增加 HTTP envelope。先保存合法的原始事实，再给出可追溯的来源与待消费输入。暂停/恢复命令及基于题目配置的评分仍由后续任务设计，不把客户端自报分数当成学习判断。

去重依据是 Graph 内部 `processed_input_keys`，而不是“原始记录是否已存在”。只有下游成功消费后才追加输入键；已落库但尚未分析的输入在恢复后继续交给下游。外层和子图共享这个字段，保证下一次子图调用仍能识别已处理的输入。事件按原 `event_id` 去重，换批次不会变成新学习事实。

#### `assess_learner`

只负责判断用户当前学习状态：

- 根据 topic、目标、用户自述和已有学习状态生成诊断问题；
- 信息不足时使用 LangGraph `interrupt` 等待回答；
- 初始阶段根据诊断回答生成用户状态；
- 后续阶段把互动、提示、重试、开放回答和章节反馈转化成学习证据；
- 更新能力判断与置信度；
- 用户指出事实错误时，把相关证据标记为待复核。

它不生成或修改 Roadmap，也不选择下一章 topic。

#### `plan_roadmap`

这是 Roadmap 的唯一写入节点：

- 初始阶段根据目标和用户状态生成 Roadmap；
- 后续阶段根据最新用户状态和证据修订 Roadmap；
- 判断整个学习目标是否已经完成；
- 未完成时选择下一个 Roadmap 节点，并给出明确的本章 topic；
- 保存新的 Roadmap 版本和选择理由。

Roadmap 的最小结构包含：版本、全局学习目标和按顺序排列的教学节点。每个节点至少有 topic、目标能力项、预期表现、前置节点和内容状态。掌握状态与证据归 LearnerState 所有，Roadmap 只通过能力项 ID 引用，避免产生两份相互矛盾的学习判断。

Planning Subgraph 到 ChapterWriter 的完整输入协议本轮不定义。当前只确认两个不变量：进入 ChapterWriter 前必须已有清晰的本章 topic；ChapterWriter 不得自行更换 topic。字段、Context 裁剪和连续性组织方式留给后续独立 Spec 与 Ticket。

### 4.2 `assemble_writer_context`

这是预留的确定性节点，不调用模型。它负责在未来约定的写作输入协议落地后，从持久化数据中组装 ChapterWriter 所需 Context。

本轮只确定它不能调用模型、不能修改 Roadmap、不能把全部历史章节无差别塞入 Context；具体输入输出字段暂不冻结。

### 4.3 `write_chapter_react`

这是整个 Graph 中唯一的 ReAct Agent。它只负责本章写作。

允许调用：

- `search_content`：通过 Tavily 搜索或抽取正文；
- `search_images`：通过 Pexels 搜索教学图片；
- `workspace`：读写当前运行的临时资料；
- `statebar`：维护当前章节写作 To-do；
- `create_chapter_package`：建立合法骨架；
- `edit_chapter_package`：修改并在同一次调用内校验；
- `finalize_chapter_package`：最终校验并固定版本；
- `request_replan`：发现任务不合理时向外层请求重新规划。

禁止调用：

- 用户状态或 Roadmap Repository；
- 任意数据库查询；
- 原始命令行；
- 任意 HTML、JavaScript 或 iframe 生成；
- 课程完成、暂停和下一章决策。

它的成功输出只有 `FinalizedChapterPackage`；`request_replan` 只是异常出口，不代表 Agent 可以自行改路线。

### 4.4 `publish_and_wait`

只有完成最终校验的 Chapter Package 才写入正式章节表并通知前端。MVP 不把半成品章节开放给用户作答。

节点发布后使用 `interrupt` 等待：

- 互动事件；
- 综合任务回答；
- 信心反馈；
- 难度、长度和文字反馈；
- “今天先到这里”；
- 用户指出的事实错误。

### 4.5 `route`

路由位于 Planning Subgraph 之后，只读取规划结果，不调用模型：

- `ready`：进入 Context 组装和章节编写；
- `complete`：固定最终状态，结束学习任务；
- `failed`：记录可恢复错误，不伪造章节或掌握结论。

阅读期间的 `pause` 由 `publish_and_wait` 直接保存恢复点。章节反馈完成后回到 Planning Subgraph，先更新用户状态，再修订 Roadmap，之后才允许决定下一章或课程完成。

## 5. Graph State

Graph State 只保存当前运行所需的信息和持久化对象的 ID，不复制整个数据库：

```python
class LearningLoopState(TypedDict):
    task_id: str
    run_id: str
    status: str
    latest_user_input: dict | None
    pending_questions: list[dict]
    learner_state_id: str | None
    roadmap_version_id: str | None
    next_chapter_topic: str | None
    current_chapter_id: str | None
    evidence_batch_id: str | None
    planning_result: dict | None
    error: dict | None
    processed_input_keys: list[str]
```

用户学习状态可以包含 Markdown 总结和结构化能力记录，但 Graph 顶层字段必须稳定、可序列化、可迁移。

## 6. 持久化

MVP 直接使用一个 PostgreSQL 数据库，但区分产品数据与 Graph checkpoint 两套职责。当前不启用 pgvector。

### 产品数据表

- `learning_tasks`：topic、目标、状态和当前恢复位置；
- `task_intakes`：创建任务时的原始输入，供证据回溯和创建幂等使用；
- `user_messages`：用户发送给 Agent 的原始对话消息；
- `learner_states`：当前学习状态快照与版本；
- `roadmap_versions`：每次生成或修订后的 Roadmap；
- `chapters`：正式 Chapter Package、摘要和版本；
- `learning_event_batches`：一次事件上传请求，用 `input_id` 保证批次幂等；
- `learning_events`：前端互动事实，按 `event_id` 幂等写入；
- `evidence_batches`：一次章节反馈经过分析后的学习证据。

### LangGraph checkpoint 表

由 `AsyncPostgresSaver` 管理，只保存 Graph 执行状态。业务代码不能把 checkpoint 当成产品查询库，前端也不能直接读取 checkpoint。

当前已实现 `db/checkpoint.py` 与 FastAPI lifespan 装配。使用独立 Psycopg 连接与默认 `chapterflow_checkpoints` Schema，通过 `CHECKPOINT_DATABASE_URL`、`CHECKPOINT_SCHEMA` 配置；应用启动时执行 saver setup，关闭时释放连接。产品 Alembic 仅检查 `chapterflow` Schema。真实 PostgreSQL 测试已验证：销毁连接与 Graph 后，以同一 `task_id/thread_id` 和新的 `run_id` 恢复中断。Planning 已有输入归一化节点，业务 Graph 连边与其余 Planning 节点尚未实现。

产品表使用 SQLAlchemy 2.0 的异步 PostgreSQL Adapter，并由 Alembic 管理迁移；LangGraph checkpoint 表由 checkpointer 自己初始化和升级，不纳入产品 Alembic migration。两组表可以位于同一个数据库，但连接装配和表所有权保持分离。

产品 Repository 的 Interface 不暴露 SQLAlchemy Session、数据库连接或 LangGraph checkpoint 类型。

## 7. FastAPI Interface

MVP 的输入按语义分开，不使用统一的 `type` envelope：

```text
POST /v1/learning-tasks
POST /v1/learning-tasks/{task_id}/messages
POST /v1/learning-tasks/{task_id}/events
GET  /v1/learning-tasks/{task_id}
GET  /v1/learning-tasks/{task_id}/chapters/{chapter_id}
GET  /v1/runs/{run_id}/stream
```

初始状态判断通过 `/messages` 接收自然语言对话，不要求用户提交 `diagnostic_answer` 表单。`/events` 只接收章节内已经发生的学习事实；请求体不重复携带路径中的 `task_id`。

暂停和恢复后续使用各自的命令接口，不伪装成学习事件。FastAPI 校验身份、任务归属和输入格式后，调用对应的 LearningLoop Interface：

```python
await learning_loop.send_message(task_id, message)
await learning_loop.record_events(task_id, event_batch)
```

SSE 只向前端发送产品状态：

- `run.started`；
- `run.stage_changed`；
- `diagnostic.required`；
- `chapter.ready`；
- `task.paused`；
- `task.completed`；
- `run.failed`。

不发送模型思维过程、完整提示词、State Bar 或原始工具调用流水。

## 8. 运行与恢复

MVP 在 FastAPI 进程内运行 Graph，不引入 Celery、Redis 或消息队列。

- API 创建 `run_id` 后启动一个受管理的异步任务；
- 前端通过 SSE 观察阶段变化；
- 每个关键节点结束后写 checkpoint；
- 进程中断后，下一次 `resume` 使用 `task_id` 对应的 LangGraph `thread_id` 继续；
- 同一个学习任务同一时间只允许一个活动运行；在短事务内使用行锁和状态版本认领运行权，不在模型调用期间保持数据库事务；重复提交使用输入 ID 做幂等处理。

MVP 仍在 FastAPI 进程内执行 Graph，不宣称具备可靠的多实例任务调度。出现真实并发或长任务积压后，再加入独立任务执行器；这不影响已经使用 PostgreSQL 保存的产品状态和 checkpoint。

## 9. Trace 扩展点

MVP 不安装 Langfuse。`RunObserver` 是一个很小的 Interface：

```python
class RunObserver(Protocol):
    async def record(self, event: RunObservation) -> None: ...
```

首版提供两个 Adapter：

- `StructuredLogObserver`：输出 JSON 日志，用于实际调试；
- `NoopObserver`：测试或显式关闭观测时使用。

记录内容限定为：`run_id`、`task_id`、节点、模型、工具名、耗时、Token、结果状态和错误类型。默认不记录用户完整回答、完整 Prompt 或模型私有推理。

未来的 `LangfuseObserver` 或 OpenTelemetry Adapter 只接入这个 seam，不进入节点业务代码。

## 10. 错误处理

- 搜索或图片工具失败：返回结构化错误，由 ReAct 决定重试、换查询或放弃该素材；
- Chapter Package 校验失败：`edit_chapter_package` 直接返回字段路径和原因，Agent 在当前循环修正；
- 达到模型或工具调用上限：本次运行标记失败，保留 checkpoint，不发布半成品；
- `request_replan`：回到 Planning Subgraph，当前本章 topic 标记为未执行并附带原因；
- 重复前端事件：按 `event_id` 幂等忽略；
- 用户指出事实错误：相关证据标记为待复核，不能继续据此提升掌握状态；
- SSE 断线：不取消 Graph，前端使用 `run_id` 重连并获取当前状态。

## 11. 后端目录结构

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
│   ├── agents/                       # 已有核心状态与输入节点，其余待实现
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
│   │   │   │       └── normalize_input.py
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

当前已经实现 `main.py`、`config.py`、`api/schemas`、`domain`、`db/models`、`db/repositories`、连接工厂、checkpoint、核心循环/规划状态与 `normalize_input`。业务 Graph、其余 Planning 节点和 ChapterWriter 仍是规划归属，有实际实现时再创建。

HTTP 模型使用 Request/Response 命名，数据库查询直接返回 Entity；领域模型表达学习概念与 JSONB 内部结构。Graph State、Agent Context 与模型结构化输出归对应 Agent 包所有，Agent 不使用 HTTP Response 作为内部上下文。

仓库根目录继续保留：

```text
contracts/      前后端共享 JSON Schema；协议的唯一事实来源
prompts/        Agent System Prompt 源文件
frontend/       React 前端
backend/        Python 后端
```

## 12. Module Interface

为了避免 FastAPI、LangGraph 和 Agent 互相渗透，外部只依赖少量主要 Interface：

```python
class LearningLoop:
    async def start_task(self, request: StartLearningTaskRequest) -> RunHandle: ...
    async def send_message(self, task_id: str, message: UserMessageRequest) -> RunHandle: ...
    async def record_events(self, task_id: str, events: LearningEventBatchRequest) -> RunHandle: ...

class PlanningModule:
    async def run(self, task_id: str, new_input: PlanningInput) -> PlanningResult: ...

class ChapterWriter:
    async def write(self, writer_input: WriterInput) -> ChapterWritingResult: ...

class LearningRepository:
    async def create_task(self, task_id: UUID, request: StartLearningTaskRequest) -> LearningTask: ...
    async def get_task(self, task_id: UUID) -> LearningTask: ...
    async def get_latest_learner_state(self, task_id: UUID) -> LearnerStateSnapshot | None: ...
    async def get_evidence_batch(self, learner_state_id: UUID) -> EvidenceBatch | None: ...
    async def get_latest_roadmap(self, task_id: UUID) -> RoadmapVersion | None: ...
```

- FastAPI 只调用 `LearningLoop`；
- 主 Graph 通过 Planning Subgraph 更新用户状态和 Roadmap；
- 主 Graph 只调用 `ChapterWriter` 和 `LearningRepository`；
- `LearningRepository` 是具体持久化实现，方法不向调用方传递 Session 或连接；查询直接返回 `db/models` 中的 Entity，不创建同字段的 Pydantic 返回包装；
- 学习任务、状态、证据和路线图分别查询，调用方组装所需 Context；HTTP Response 由 API 层按需转换；
- ChapterWriter 只接触自己的 Context 和工具；
- `WriterInput` 的字段由后续独立 Spec 决定，本设计不提前冻结；
- PostgreSQL、模型供应商和未来 Trace 平台都位于可替换 seam 后面。

## 13. 测试策略

MVP 必须覆盖：

1. 信息不足时 Planning Subgraph 会 interrupt，并能在回答后恢复；
2. `assess_learner` 只更新用户状态，不修改 Roadmap；
3. `plan_roadmap` 生成或修订 Roadmap，并选择明确的下一章 topic；
4. ChapterWriter 无法访问或修改 Roadmap；
5. 非法 Chapter Package 无法发布；
6. 第一章反馈会进入 Planning Subgraph，并影响第二章 topic；
7. `ready`、`pause`、`resume`、`complete` 四条路径可恢复；
8. 重复事件不会产生重复证据；
9. 外部搜索失败不会导致发布半成品；
10. PostgreSQL 产品状态与 LangGraph checkpoint 可以分别恢复；
11. 从 FastAPI 输入到 `chapter.ready` 的完整纵切可以使用 Fake Model 和 Fake Tools 稳定运行。

真实 Tavily、Pexels 和模型调用只做显式开启的 smoke test，不进入默认测试套件。

## 14. MVP 非目标

- Langfuse、OpenTelemetry UI 或自建 Trace 平台；
- Redis、Celery、Kafka 和独立任务执行器；
- pgvector、向量数据库和语义检索；
- 多 Agent 或并行子任务；
- Learning History 语义检索；
- 图数据库和知识图谱；
- 代码执行沙箱；
- 音频、视频和复杂图表；
- 多实例部署与自动扩缩容；
- 在服务端渲染 React 前端。

这些能力只有在 MVP 的真实运行数据证明存在需求后再加入。
