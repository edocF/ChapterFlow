# ChapterFlow Agent 架构重构 Review 总览

> 本次重构把 ChapterFlow 从「手写大图 + 自定义 `LLMProvider` + CLI 入口」彻底迁移为 **纯 HTTP/Web 入口 + LangChain 1.5 `create_agent` + 标准 `BaseChatOpenAI` + 13 层洋葱式 `AgentMiddleware` 栈**。  
> 下方每篇模块/中间件文档都按同一套结构编写：**先说人话讲定位 → 按真实请求链路串联 → 逐个函数交代输入/输出/作用 → 明确列出编写代码时替你做过的小假设与工程决定**，方便你逐块 Review、拍板或微调。

---

## 1. 一句话看懂这次重构改了什么

1. **砍掉 CLI 支线**：删除 `chapterflow/cli/`、`chapterflow/__main__.py` 与 `typer`/`rich` 依赖，收敛为纯 FastAPI 后端 + React 前端。
2. **模型层接入 LangChain 原生生态**：删掉自定义的 `LLMProvider` / `OpenAICompatProvider`，用工厂函数 `make_chat_model` 直接返回标准 `BaseChatOpenAI`，工具也直连模型接口。
3. **拆掉 600 行胖 `AgentLoop` 和手写 `build_agent_graph`**：`AgentLoop` 退化成一层薄门面（只管加锁、拼装上下文、调用图、处理取消和重置），真正干活的 13 项横切职责拆成 **3 个 LangChain 原生中间件 + 10 个自定义中间件**，由 `create_agent` 一次编译复用。
4. **守住 Prompt Caching 与产品契约**：拒绝无状态清理上下文的内置 `ContextEditingMiddleware`，保留基于状态的 `ToolFoldingMiddleware`；入口冻结 `turn_environment`；保留前端交互书协议与 `UserInput` 断点提问恢复。

---

## 2. 端到端功能链路总图

从用户在前端点击「生成章节 / 发送消息」开始，一条请求穿过各模块的真实流转如下：

```mermaid
flowchart TD
    UI["React 前端<br/>ExecutionProgress / TodoPanel"] -->|HTTP POST & SSE| API["FastAPI 应用<br/>app.py / BookService"]
    API -->|单活防重入 + 进度缓冲| RT["AgentRuntime (runner.py)"]
    RT -->|process_direct / resume_direct| AL["AgentLoop 薄门面 (loop.py)<br/>加 SessionGuard 锁 · 冻结 turn_environment"]
    AL -->|ainvoke| GRAPH["create_agent 编译图"]

    subgraph INBOUND["模型调用前（自外向内穿过 awrap_model_call）"]
        M_ASK1["AskUserMiddleware<br/>按会话权限裁剪 ask_user 工具"] --> M_PROG1["ProgressMiddleware<br/>推 model_started 事件"]
        M_PROG1 --> M_TODO1["TodoListMiddleware (内置)<br/>提供 write_todos 工具"]
        M_TODO1 --> M_CTX["ContextPromptMiddleware<br/>拼 SystemMessage + 环境快照"]
        M_CTX --> M_WEB1["WebResultMiddleware<br/>网页超大原文投影为摘要预览"]
        M_WEB1 --> M_FOLD["ToolFoldingMiddleware<br/>超阈值历史工具批次折叠"]
        M_FOLD --> M_IMG["InspectImageMiddleware<br/>看图多模态 + DeepSeek 关 thinking + 失败回退"]
    end

    GRAPH --> M_LIMIT_B["ModelCallLimitMiddleware (内置)<br/>abefore_model: 超上限直接结束"]
    M_LIMIT_B --> INBOUND
    INBOUND --> LLM["BaseChatOpenAI (DeepSeek / OpenRouter)"]

    subgraph AFTER["模型返回后（自内向外穿过 aafter_model）"]
        A_LIMIT["ModelCallLimitMiddleware (内置)<br/>run_model_call_count + 1"] --> A_PROG["ProgressMiddleware<br/>有 tool_calls 时推思考消息"]
        A_PROG --> A_INV["InvalidToolCallMiddleware<br/>畸形 JSON 补错误回执打回 model"]
        A_INV --> A_ASK["AskUserMiddleware<br/>拦截混批/未回收子代理"]
        A_ASK --> A_SUB["SubagentMiddleware<br/>有未领取子任务则注入 wait_subagent"]
        A_SUB --> A_BOOK["BookCompletionMiddleware<br/>整书校验/入库/不合格打回修复"]
    end

    LLM --> AFTER
    AFTER -->|有有效 tool_calls| TOOLS["ToolNode + awrap_tool_call<br/>Progress → Sandbox → WebResult → AskUser → Subagent → ToolError"]
    TOOLS -->|回环| M_LIMIT_B
    AFTER -->|结束| END_NODE["SubagentMiddleware.aafter_agent 收尾<br/>BookCompletionMiddleware.aafter_agent 兜底标记 failed"]
```

---

## 3. 分模块 Review 文档导航

### A. 核心架构模块（5 篇）

| 文档 | 覆盖代码文件 | 核心改动一句话 |
|---|---|---|
| [01. CLI 移除与纯 HTTP 入口收敛](./01-cli-removal.md) | 删 `chapterflow/cli/`、`__main__.py`、改 `pyproject.toml` | 彻底移除命令行与 `typer`/`rich`，唯一入口收敛为 FastAPI |
| [02. ChatModel 工厂与工具直连](./02-chat-model-provider.md) | `providers/chat_model.py`、`tools/web.py`、`tools/image_search.py`、`tools/public_fetch.py`、`tests/fakes/chat_model.py` | 删除 `LLMProvider`，统一改用 `BaseChatOpenAI` 与标准 `BaseChatModel` |
| [03. 图状态、消息修复与工具适配](./03-state-messages-and-tools.md) | `agent/state.py`、`agent/messages.py`、`agent/tools/todos.py`、`agent/tools/subagent.py` | 抽出共享状态 Schema、坏调用修复工具函数与无状态子代理工具 |
| [04. AgentLoop 薄门面、子代理与恢复](./04-agent-loop-and-user-input.md) | `agent/loop.py`、`agent/subagent.py`、`agent/user_input.py`、`agent/factory.py`、`livingbook/agent.py`、`api/app.py`（删 `graph.py`） | 把主/子 Agent 迁至 `create_agent`，重写断点提问节点名与收尾节点 |
| [05. 服务层与前端进度对齐](./05-service-and-ui-alignment.md) | `livingbook/service.py`、`ui/src/components/reading/ExecutionProgress.tsx` | 让进度查询和事件时间线兼容原生 `write_todos` 与历史 `todo_write` |

### B. LangChain 原生（Built-in）中间件（3 篇）

| 文档 | 类名 | 它替我们省掉了什么自研代码 |
|---|---|---|
| [01. ModelCallLimitMiddleware](./middlewares/01-builtin-model-call-limit.md) | `langchain.agents.middleware.ModelCallLimitMiddleware` | 替代手写 `iterations` 计数、`route_after_model` 与 `finish_limit` 节点 |
| [02. TodoListMiddleware](./middlewares/02-builtin-todo-list.md) | `langchain.agents.middleware.TodoListMiddleware` | 替代 `TodoWriteTool`（155 行自研工具类与手工 `PlanningState` 维护） |
| [03. ToolErrorMiddleware](./middlewares/03-builtin-tool-error.md) | `langchain.agents.middleware.ToolErrorMiddleware` | 统一把未捕获的工具异常转成 `status="error"` 的 `ToolMessage` |

### C. 自定义领域中间件（10 篇，一中间件一篇）

| 序号 | 文档 | 执行层级 | 负责的事 |
|---|---|---|---|
| 04 | [ContextPromptMiddleware](./middlewares/04-context-prompt.md) | 模型输入路径 | 压平静态系统提示、冻结环境信息并临时修复历史未配对坏工具调用 |
| 05 | [ToolFoldingMiddleware](./middlewares/05-tool-folding.md) | 模型输入路径 | 达阈值后批量折叠早期大工具批次，状态持久化批次 ID 护住 Prompt Cache |
| 06 | [WebResultMiddleware](./middlewares/06-web-result.md) | 模型输入 + 工具包装 | 超 6KB 网页结果落盘到 `/workspace/work/research/`，模型只看紧凑摘要 |
| 07 | [InspectImageMiddleware](./middlewares/07-inspect-image.md) | 模型输入路径 | 把看图结果转多模态消息，在 DeepSeek 关闭 thinking，投递失败自动退回纯文本 |
| 08 | [InvalidToolCallMiddleware](./middlewares/08-invalid-tool-call.md) | 模型返回后 | 规范化畸形 JSON 参数工具调用；若全军覆没则补错误回执打回 `model` 自愈 |
| 09 | [ProgressMiddleware](./middlewares/09-progress.md) | 模型前后 + 工具包装 | 发射 `model_started`、`message`、`tool_started`、`todo/write`、`tool_finished` SSE 事件 |
| 10 | [SandboxMiddleware](./middlewares/10-sandbox.md) | 工具包装 | 首次调用沙箱工具时加锁懒启动沙箱，并向工具透传 `sandbox` 与 `on_progress` |
| 11 | [AskUserMiddleware](./middlewares/11-ask-user.md) | 模型前 + 返回后 + 工具包装 | 控制 `ask_user` 可见性，拦截非法混批，并通过 LangGraph `interrupt` 挂起与校验恢复 |
| 12 | [SubagentMiddleware](./middlewares/12-subagent.md) | 生命周期 + 工具包装 + 返回后 | 创建/回收 `SubagentGroup`，模型想提前交卷时强插 `wait_subagent` 领结果 |
| 13 | [BookCompletionMiddleware](./middlewares/13-book-completion.md) | 返回后 + 退出兜底 | `required_output="book"` 时执行整书校验与落库，不合格打回修复，超预算兜底标 `failed` |

---

## 4. `AGENTS.md` Prompt Caching 必查项总报告

1. **相邻请求首次差异位置与原因**：
   - 在同一个新会话（或正常恢复流程）内：**无首次差异**——`ContextPromptMiddleware` 保持与原有 `ContextBuilder` 完全一致的系统块顺序，`TodoListMiddleware(system_prompt="")` 不额外注入冗长英文段；`turn_environment` 仍在 `AgentLoop._process_direct_locked` 入口冻结在首条 `HumanMessage.additional_kwargs` 中。
   - 仅当**跨版本恢复重构前保存的老 SQLite Checkpoint** 时：首次差异出现在模型绑定的**工具列表定义中**，原因是旧工具 `todo_write` 已替换为 LangChain 原生 `write_todos`（工具名和 schema 字段完全兼容前端显示，`TodoListMiddleware` 参数 schema 仅含 `todos` 列表）。
2. **预期缓存影响**：
   - 重构前遗留的旧会话在首次恢复时会**在工具定义处发生一次缓存前缀失效并重建**，之后同一轮所有工具调用与二次恢复复用重建后的新前缀。
   - 所有新开启的会话在多轮调用、`ask_user` 中断恢复及 `ToolFoldingMiddleware` 折叠批次稳定期间，**相邻请求公共前缀 100% 一致**。
3. **验证证据**：
   - 已在 [test_prompt_cache.py](../../tests/integration/test_prompt_cache.py) 全部集成测试上实测通过（含图片重写隔离、`write_todos` 跨暂停恢复前缀一致、`ToolFoldingMiddleware` 折叠前后命中与 `read_folded_result` 分页回读）。
   - 注意：本报告基于单元测试与本地集成测试（`FakeChatModel`）确认前缀等价性，线上真实 API 的缓存读取率与延迟仍需通过实网评测脚本（如 `checks/eval_livingbook_delivery.py`）统计验证。
