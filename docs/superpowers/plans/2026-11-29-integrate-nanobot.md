# nanobot 接入 Implementation Plan

> 历史计划：已被 [AgentBase 替换计划](2026-12-01-agentbase-foundation.md) 替代。原提取版底座已删除，以下仅供追溯。

用户已授权接入。Spec：`../specs/2026-11-29-nanobot-chapterflow-foundation-design.md`。

直接在当前工作区实施，不丢弃已有改动，不提交。使用 subagent-driven-development 分别实现明确接口后的执行核心、工具和接入层，主 Agent 负责前端与整体验证。

- [x] 从固定 nanobot 源码提取并精简 AgentLoop/AgentRunner 执行行为、DeepSeek 单 provider、SQLite 会话、Skills/记忆；保留 MIT 与逐文件来源映射。
- [x] 文件/命令工具及父任务内并行子任务，角色权限、任务工作区限制、超时取消和输出预算。
- [x] FastAPI 聊天 WebSocket、历史、停止、会话隔离和连接生命周期。
- [x] 前端通过显式运行模式接入真实陪读聊天，保留可运行的离线演示。
- [x] 受控 provider 覆盖执行循环/工具纠错/子任务/记忆/停止/重连；无 PostgreSQL 测试集、Ruff、Pyright、前端测试和构建通过。
- [ ] 本地 PostgreSQL 集成测试重跑：2026-11-30 本机 5432 不可连接，全量运行停在数据库迁移，已终止等待。
- [ ] 真实 DeepSeek 冒烟：本地未配置 API Key，未发送真实模型请求。

接口约定：`runtime.loop.AgentLoop(root: Path, provider: Provider)`；`async run(session_id, role, content, context, emit)` 返回最终文本；`history(session_id)` 返回公开消息；`cancel(session_id)` 停止任务；`aclose()` 关闭。emit 是异步 dict 事件回调。Provider `async complete(messages, tools, emit)` 返回含 content/tool_calls/reasoning_content/usage 的 dict。

工具约定：`tools.registry.ToolRegistry` 提供 `definitions()` 与 `async execute(name, arguments)`。`tools.builtin.build_tools(workspace: Path, memory_root: Path, role: str, delegate)` 返回 registry；delegate 是 async(task: str) -> str，由 Loop 提供独立上下文并共享预算/取消。具体 Python 类型由模块所有者补齐并相互同步。

本轮是底座接入，不声称完整学习业务、路线更新和正式章节发布已经实现；真实 DeepSeek 验证需要本地配置 API Key，不打印或读取已有密钥内容。

## 2026-11-30 验证与实施取舍

- 后端 `pytest -q --ignore=tests/integration/persistence`：59 passed，1 skipped；唯一跳过项为环境禁止创建 symlink/junction，路径穿越与工作区校验测试已运行。Ruff 通过，严格 Pyright 0 errors / 0 warnings。
- 前端35项测试通过，生产构建通过。新增测试验证流式回复、消息ID过滤、停止保留部分回复、刷新恢复运行回合且不重复提交。
- 独立复核发现Windows extended cwd经CMD退回系统目录，已用PowerShell执行并通过真实文件写入/目录断言红绿验证；发现前端遗漏运行回合恢复，已加入启动附着与history恢复、running防重入及message_id过滤。
- 保留上游Windows Job实现确保停止整个子进程树；没有增加其他平台、MCP或额外执行框架。
- 记忆首版按学习任务隔离，同任务跨会话持久共享；用户级跨任务偏好记忆暂未实现。Skills支持本地SKILL.md按名加载，不承诺自动执行技能脚本或完整资源加载器。
- 较早历史对话使用有界原文摘录，未实现模型生成的语义摘要；这样保留有限上下文且避免额外后台维护流程。
