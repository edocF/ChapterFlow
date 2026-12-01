# ChapterFlow 后端包结构设计

> 历史重构记录（2026-11-29 标记）：HTTP schema、领域模型与产品存储的归属仍可参考；Graph / Agent 目录已清理。当前结构见 [后端说明](../../README.md)，不按本文件重新创建旧执行包。

## 目标

ChapterFlow 后端同时包含 HTTP API、LangGraph 学习循环、Chapter ReAct Agent 和 PostgreSQL 持久化。FastAPI 只是一个入口，不能成为整个后端的组织中心。

本次调整只解决目录、模型归属和 Repository 返回类型，不增加 Graph 节点、Agent 工具或新的产品表。

## 模型分类

### HTTP Schema

前端请求与响应使用 Pydantic 模型，统一放在 `api/schemas/`，按业务主题命名文件，不创建 `dto.py` 或 `vo.py`。

- 请求类型使用 `Request` 后缀，例如 `StartLearningTaskRequest`；
- 响应类型使用 `Response` 后缀，例如 `LearningTaskResponse`；
- 简单路径参数和查询参数直接使用 Python 类型，不额外包装。

### Database Model

数据库表使用 SQLAlchemy ORM model，统一放在 `db/models/`。类名使用业务名，不使用 `Row`、`Stored` 或 `RepositoryModel` 后缀。

Repository 查询后直接返回 ORM model，不再复制成字段相同的 Pydantic 模型。

### Domain Model

`LearnerState`、`Evidence`、`Roadmap` 和 `PlanningResult` 等学习领域结构放在 `domain/`。这些模型表达业务含义或 JSONB 内部结构，不代表 HTTP 请求，也不直接映射一张数据库表。

### Agent State 与 Agent Schema

LangGraph State、运行时 Context 和模型结构化输出归 Agent 自己所有：

- Graph State 放在 `agents/<agent>/state.py`；
- Agent Runtime Context 放在 `agents/<agent>/context.py`；
- 模型或工具的结构化输入输出放在 `agents/<agent>/schemas.py`；
- Agent 不引用 HTTP Response 模型。

## 目标目录

```text
backend/src/chapterflow/
├── main.py
├── config.py
├── api/
│   ├── dependencies.py
│   ├── errors.py
│   ├── routes/
│   └── schemas/
│       ├── learning_tasks.py
│       ├── messages.py
│       └── learning_events.py
├── agents/
│   ├── core_loop/
│   │   ├── graph.py
│   │   ├── state.py
│   │   ├── context.py
│   │   └── nodes/
│   └── chapter_writer/
│       ├── agent.py
│       ├── schemas.py
│       ├── prompts.py
│       └── tools/
├── services/
├── domain/
│   ├── enums.py
│   ├── evidence.py
│   ├── learner_states.py
│   ├── roadmaps.py
│   └── planning.py
├── db/
│   ├── base.py
│   ├── session.py
│   ├── models/
│   │   ├── learning_tasks.py
│   │   ├── messages.py
│   │   ├── learning_events.py
│   │   ├── learner_states.py
│   │   └── roadmaps.py
│   └── repositories/
│       ├── errors.py
│       └── learning.py
├── integrations/
└── observability/
```

目录只在有实际实现时创建，不添加空包或占位文件。

## 数据流

HTTP 输入：

```text
Request Schema -> FastAPI Route -> 业务调用 -> Repository -> ORM Model
ORM Model -> Response Schema -> HTTP Response
```

Agent 输入：

```text
Graph State -> Graph Node -> 业务调用/Repository -> ORM Model
ORM Model + Domain Model -> Agent Context -> Agent Schema
```

## Repository 约束

- Repository 只负责持久化行为、事务、并发控制和数据库约束；
- 查询直接返回 ORM model；
- 不再定义 `RepositoryModel`；
- 不再返回 `CreateTaskResult`、`StoredLearnerState`、`StoredRoadmapVersion`；
- Repository 不组装 `TaskContext`，需要组合数据的调用方分别查询后自行组装；
- 当前只有 PostgreSQL 产品实现，不额外增加没有第二个真实实现的抽象层；测试 fake 只用于验证相同行为。

## 当前重构范围

本次保留现有数据库行为和表结构，包括任务创建幂等、消息幂等、学习事件批次、状态版本、证据来源校验、路线图版本和运行锁。

以下内容不在本次重构中：

- 删除或改造 `learning_event_batches`；
- 新增独立 `competencies` 表；
- 实现 FastAPI 学习任务路由；
- 实现 LangGraph 节点；
- 实现 Chapter Writer。
