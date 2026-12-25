# Task 2 Review：通用阶段 Agent 构造器 `build_stage_agent`

> 日期：2026-12-18 · 对应计划 Task 2（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

实现了整个编书架构最核心的复用底座 **`build_stage_agent` 与 `run_stage_agent`**，同时在事件模型 `EventKind` 中补齐了多阶段编书所需的 5 个进度/门禁事件类型。

它让后续 Stage 0～5 的每一个专职角色（研究员、剧本架构师、主笔、交互专家、统稿师、模拟读者、视觉审阅）都**严格遵循你重构后的架构风格**：用 `langchain.agents.create_agent(...)` 装配各自的工具和按需挑选的现有中间件，而不是再另造一套 Agent 循环。

---

## 2. 代码与架构全景

### 新增与修改文件
- [stage_agent.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stage_agent.py)（新建）— 阶段 Agent 声明式规格、构造器与带进度/冻结上下文的执行器。
- [events.py](file:///d:/Project/ChapterFlow/chapterflow/runtime/events.py)（修改）— 在 `EventKind` 中新增 `stage_started`、`stage_finished`、`review_round`、`publication_halted`、`publication_degraded`。
- [test_stage_agent.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_agent.py)（新建）— 6 项单元测试（覆盖事件投影、前缀冻结、校验、异常兜底与全中间件组合）。

### 功能链路

```text
各阶段定义 StageAgentSpec (stage, actor, system_prompt, tools, 中间件开关)
   │
   ▼
build_stage_agent(spec, chat_model, sandbox, ...)
   └─ langchain.agents.create_agent(
         model, tools, system_prompt, middleware=[...],
         response_format, state_schema=ChapterFlowAgentState, context_schema=RunContext
      )
   │
   ▼
run_stage_agent(agent, prompt, stage, actor, thread_id, frozen_env, on_progress)
   ├─ 1. 发送 stage_started 事件（自动注入 stage + actor）
   ├─ 2. 组装静态首条消息: HumanMessage(f"{frozen_env}\n\n{prompt}")
   ├─ 3. 调用 agent.ainvoke(..., context=RunContext(on_progress=tagged_progress))
   │      └─ ProgressMiddleware 发出的 model_started / tool_started / tool_finished 自动带上 stage & actor
   └─ 4. finally 发送 stage_finished(success=True/False)，返回 output_text / structured_response / sandbox
```

### 每个文件实现了什么方法 / Model

1. **[stage_agent.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stage_agent.py)**：
   - `StageAgentSpec`（`frozen dataclass`）：声明单个阶段 Agent 的角色名、系统提示词、工具列表、最大迭代步数 `max_iterations`、可选中间件开关（`use_sandbox` / `use_web_results` / `use_inspect_image` / `use_tool_folding`）、`response_format` 与 `model_override`。
   - `_UnconfiguredStageModel`：仿照 `AgentLoop` 的空模型占位，允许 `chat_model=None` 时图仍能编译，真正调用时才报错。
   - `_tool_error_message(error, request)`：统一工具异常回执格式。
   - `build_stage_agent(...) -> CompiledStateGraph`：按 `AgentLoop` 同款顺序拼装中间件并调用 `create_agent`。
   - `run_stage_agent(...) -> dict`：包装带 `stage`/`actor` 标签的 `on_progress`、拼接冻结的 `frozen_env`、执行图并提取终态文本或结构化结果。

2. **[events.py](file:///d:/Project/ChapterFlow/chapterflow/runtime/events.py)**：
   - `EventKind` 新增：`stage_started`、`stage_finished`、`review_round`、`publication_halted`、`publication_degraded`（注意 `AgentEvent` 本身早已包含 `stage` 和 `actor` 字段，这次直接接通复用）。

### 该 Agent 的上下文、工具与中间件（核心复用说明）
- **上下文设计**：故意**不挂**主对话用的 `ContextPromptMiddleware`（它会读取通用 `livingbook-identity`、Skills 目录和 Memory），而是直接把角色专属的静态 `spec.system_prompt` 交给 `create_agent`，再把外层冻结好的 `frozen_env` 拼在 `HumanMessage` 头部。这样既隔绝无关上下文噪音，又保证多轮工具调用期间 Prefix 完全稳定、命中 Prompt Cache。
- **工具集合**：由调用方通过 `StageAgentSpec.tools` 精确授予（例如调研员只有搜索/抓取，主笔没有前端和联网写权）。
- **中间件栈（100% 复用 `chapterflow/agent/middleware/` 与 LangChain 内置）**：
  - **常驻**：`InvalidToolCallMiddleware`（坏 JSON 工具调用自愈）→ `ProgressMiddleware`（流式进度投影）→ `ModelCallLimitMiddleware`（步数上限控制）→ 末位 `ToolErrorMiddleware`（工具错误转文本回执）；
  - **按需挂载**（按与 `AgentLoop` 完全一致的相对顺序）：`WebResultMiddleware`（网页超长内容落盘、模型只看预览）→ `ToolFoldingMiddleware`（长任务批量工具回执折叠）→ `InspectImageMiddleware`（看图消息展开与 DeepSeek thinking 兼容回退）→ `SandboxMiddleware`（沙箱按会话懒准备与 binding 注入）。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_stage_agent.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_agent.py) 跑失败（`ModuleNotFoundError`），再写实现。
2. **Pytest（authoring + 原有中间件回归）**：
   - `tests/unit/authoring/` → **11/11 通过**（含 `test_stage_agent.py` 6 项，覆盖 `stage_started/finished` 标签、`frozen_env` 前缀一致、`InvalidToolCallMiddleware` 自愈、`ToolErrorMiddleware`、`ModelCallLimitMiddleware`、`response_format`、`WebResultMiddleware`、`ToolFoldingMiddleware`、`SandboxMiddleware`）；
   - `tests/unit/test_lifecycle_middlewares.py tests/unit/test_model_middlewares.py tests/unit/test_tool_progress.py` → **11/11 通过**，确认改动 `events.py` 未破坏任何既有中间件。
3. **静态检查与类型检查**：`ruff check` 全部通过；`pyright` **0 错误、0 警告**。

### 替你做的工程决策
- **`use_web_results=True` 强制校验 `sandbox is not None`**：因为复用的 `WebResultMiddleware` 会把超过 6,000 字符的搜索/抓取原文写入沙箱工作区，必须在构图阶段提前暴露缺参错误。
- **阶段 Agent 不走 `ContextPromptMiddleware`**：不同阶段的职责差异极大（剧本师 vs 视觉审校），用独立静态 `spec.system_prompt` 比复用统一书稿身份模板更干净、缓存命中也更稳。
- **`StageAgentSpec.model_override` 留作调用方选模型依据**：`build_stage_agent` 接收已构建好的 `chat_model`，具体“哪一阶段用快模型、哪一阶段用强推理/多模态模型”由各阶段工厂调用 `make_chat_model(config, model=spec.model_override)` 决定。

---

## 4. 哪一个地方是你最应该关注的

1. **[stage_agent.py#L93-L110](file:///d:/Project/ChapterFlow/chapterflow/authoring/stage_agent.py#L93-L110) 的中间件排序**：顺序严格对齐了你重构后的 `AgentLoop._build_graph`（`InvalidToolCall` → `Progress` → `ModelCallLimit` → `WebResult` → `ToolFolding` → `InspectImage` → `Sandbox` → `ToolError`）。如果你后续在 `AgentLoop` 调整了中间件顺序或新增全局中间件，记得同步检查这里。
2. **`spec.max_iterations` 与 `run_stage_agent(..., max_iterations=...)` 的同步**（[stage_agent.py#L96,L134,L158](file:///d:/Project/ChapterFlow/chapterflow/authoring/stage_agent.py#L96)）：前者控制 `ModelCallLimitMiddleware`，后者控制 LangGraph `recursion_limit`。如果某阶段配置了大于 12 步的工具循环，调用 `run_stage_agent` 时也应传入匹配的 `max_iterations`，避免 LangGraph 提前触发 `recursion_limit`。
