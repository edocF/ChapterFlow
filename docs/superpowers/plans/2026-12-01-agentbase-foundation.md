# 最新执行状态

用户进一步要求直接合并为客户端。旧外部包方案被替代：源码已迁入根目录 chapterflow/，界面为 ui/，依赖、配置、启动和测试统一到根目录。下文仅记录此前阶段。

客户端迁移验证：根目录 Python 测试 59 项、核心离线检查 50 项、界面测试 41 项通过；Ruff、Pyright、pip check 和界面构建通过。根启动器 chapterflow.cmd 实测同一进程提供界面、静态资源及本机 Gateway。wheel 构建通过，提示词、Skills 和 HTML 资源完整，无外部 agentbase 依赖。独立审查验证 72 个模块可导入，并发现迁移命令未读项目 .env；已通过失败测试复现并修复，同时覆盖显式 Alembic 配置和 URL 编码密码。backend、frontend、.upstream 和 THIRD_PARTY 代码目录均已移除；Windows 无法删除的两份生成缓存移入忽略的临时目录，不含旧代码。真实模型和沙箱调用仍需用户配置密钥和服务。

# AgentBase Foundation Implementation Plan

**Goal:** 用 edocF/AgentBase 替换原 nanobot Harness/Gateway。
**Architecture:** 固定上游 Git 提交作为 Python 依赖；直接复用上游 FastAPI/Runtime，前端改用 HTTP/SSE。
**Spec:** `docs/superpowers/specs/2026-12-01-agentbase-foundation-design.md`

## 约束与检查重点

- 在当前工作区保留用户已有未提交修改；只删除明确被替换的底座。
- 不修改上游执行代码；不删除数据库、聊天存储或密钥。
- 校验取消、刷新不重发、失败后恢复、同源代理与未配置状态。

## Task 1: 后端接入

- [x] 安装已克隆 AgentBase；依赖固定提交。
- [x] 先写使用真实 AgentRuntime 的 Gateway 集成测试并运行，确认旧入口不满足新协议。
- [x] `main.py` 直接装配上游应用与生命周期；配置读取后端 .env 和上游用户 JSON。
- [x] 删除旧 runtime/tools/gateway 和对应测试、旧配置；保留产品包。
- [x] 验证 Gateway 与现有不依赖数据库的测试、ruff、pyright。

## Task 2: 前端协议

- [x] 先写 HTTP/SSE、终态、取消、刷新重连、失败恢复及重复输入测试，运行失败。
- [x] 改造 `live-companion.ts`，更新 Vite 同源代理，保留原有调用接口。
- [x] 执行前端测试、类型检查和构建。

## Task 3: 清理与交付

- [x] 更新 README、环境示例、来源说明，标记旧设计过时。
- [x] 校验路径后删除旧 nanobot 源码副本。
- [x] 检查残留导入；运行上游离线验收与项目检查；记录实际服务验证范围。

执行记录：按用户直接替换指令在现有工作区实施；不提交或覆盖其他未提交工作。使用原生 `/turns` 避免维护旧 WebSocket 兼容层。实现与验证进度在本计划更新。

## 验证记录（2026-12-01）

- 后端全量 `pytest -q`：54 passed，含现有 PostgreSQL 产品持久化测试。
- 后端 Ruff、严格 Pyright、`pip check`：通过；安装元数据包含固定 Git 提交依赖。
- 前端全量测试：41 passed，含 11 项 AgentBase 协议测试；TypeScript 与默认生产构建通过。
- AgentBase 上游离线检查：50 passed。上游 CLI 测试中的示例 DSN `postgresql://unused` 缺少数据库，使用仅用于离线替身的进程配置 `AGENTBASE_CHECKPOINT__POSTGRES_DSN=postgresql://unused/checks` 满足校验；未修改上游代码。
- 真实启动 Vite 与脚本 Agent 的原生 Gateway：HTTP 202、SSE 终态、最终结果、取消通过；外部 Origin 返回 403；测试服务随后停止。
- 独立审查发现刷新竞争、取消后重试和开始响应丢失三项问题；逐项先写失败测试，再修复，全量套件通过。
- 旧底座目录与本地 nanobot 副本不存在，剩余代码无旧底座导入；上游 clone 工作树干净。
- 当前没有 `backend/.env`，未配置真实模型密钥或 AgentBase checkpoint URI。未调用真实模型或创建 OpenSandbox；运行配置与初始化命令已写入后端说明。
