# ChapterFlow 旧执行框架清理 Implementation Plan

> 历史计划：记录此前清理工作；当前底座以 [AgentBase 替换计划](2026-12-01-agentbase-foundation.md) 为准。

> **For agentic workers:** Use superpowers:executing-plans for this focused cleanup. 用户已要求先清理当前仓库；本计划不实施 nanobot 提取，不改前端。

**Goal:** 删除被 nanobot Harness 方向替代的执行代码与依赖，保留可复用的产品基础。

**Architecture:** 保留 FastAPI 健康检查、Pydantic 输入协议、学习领域模型、SQLAlchemy 产品存储与迁移。删除旧 Graph State、Planning 归一化节点和 checkpoint；暂不创建新的 Harness / Gateway 空壳。

**Tech Stack:** Python 3.12、FastAPI、Pydantic、SQLAlchemy、Psycopg、Alembic；现有 React 前端保持原状。

**Spec:** 用户本轮“先把 ChapterFlow 目前的代码清理，只留下要用的”以及 `docs/superpowers/specs/2026-11-29-nanobot-chapterflow-foundation-design.md` 中无 LangGraph 的方向。

## Global Constraints

- 原地清理用户当前工作区，不重置已有前端和文档改动，不创建脱离这些未提交内容的工作树。
- 不删除产品数据库、迁移、现有数据、`.env`、本地 Python 环境或 nanobot 源码。
- 只删除随旧执行能力失效的代码和测试；保留产品契约、证据溯源、持久化与幂等验证。
- 本轮不重写 Agent、不扩展新功能、不提交用户尚未提交的工作。

## Review Focus

- FastAPI 启动不再连接已经移除的 checkpoint 数据库。
- 保留的产品数据库测试可独立收集，不导入旧 Agent 包。
- Psycopg 仍服务于 SQLAlchemy；只去掉 checkpoint 专用 pool extra。
- 旧设计与 Prompt 明确标记为历史资料，不能继续指导当前实现。
- 用户已有前端改动保持原样，现有测试与构建继续运行。

## Task 1：删除旧执行链并收紧启动配置

- [x] 删除 `backend/src/chapterflow/agents/`、`db/checkpoint.py` 以及对应 Graph / checkpoint 测试。
- [x] 两项 normalize_input 集成测试改为直接调用 Repository，保留学习事件证据溯源、消息内容校验与重复冲突行为覆盖，删除旧 Agent 导入。
- [x] `create_app(settings: Settings | None = None) -> FastAPI` 仅装配当前健康路由；删除 checkpoint lifespan。
- [x] Settings 保留产品 `database_url` 与 `app_env`，移除 checkpoint 配置及尚无消费者的日志配置。
- [x] 删除 LangChain、LangGraph、checkpoint、未使用的 structlog 依赖，Psycopg 改为 binary extra。
- [x] 更新已有 config / health 测试，验证应用 lifespan 在不可连接的数据库地址下仍能启动并响应健康检查。

## Task 2：同步当前入口与验证

- [x] 更新根 README、后端 README、`.env.example` 和产品概述的当前状态。
- [x] 对旧后端设计/计划、旧章节 Prompt 加历史状态提示，保留可追溯内容。
- [x] 运行后端完整 pytest、Ruff、Pyright；运行前端测试与构建。
- [x] 检查剩余源代码/依赖引用，执行独立复核，记录结果。

## 执行记录

- 清理前：后端无数据库测试集（unit / contract / architecture / health）52 项通过。
- 取舍：Graph 专用输入归一化整体删除，不为未来 Harness 保留无人调用的 Graph State 包装；输入 schema 与 Repository 的事实保存和幂等逻辑保留。
- 验证：更新后的 3 项 config / health 测试先因仍要求 checkpoint 配置而失败；清理后后端全量 49 项通过（含真实 PostgreSQL 持久化）。Ruff 通过，Pyright 0 errors / 0 warnings。
- 前端基线 30 项测试通过，清理后生产构建通过；未改动前端源码。
- 新增/删除范围已检查 `git diff --check`；剩余后端源代码、测试、依赖与示例配置无 LangGraph / LangChain / checkpoint / 旧 core_loop 引用。
- 独立只读复核未发现 Critical / Important / Minor 问题；额外禁止旧执行依赖导入后，保留模块仍可导入，应用 lifespan 与健康检查正常。
- 复核范围取舍：归一化的时区标准化、Graph 消费键属于已删除能力，不在本次重建；nanobot 接入、任务 API 和既有前端改动不属于本次清理。产品 Repository 及数据表保持不变。
