# 自定义中间件 08：`InvalidToolCallMiddleware`

## 1. 一句话定位与改动背景

这是专治大模型偶尔输出**半截畸形 JSON 工具参数（如输出被 `max_tokens` 截断导致 JSON 没闭合）**的自愈中间件（源码位于 `chapterflow/agent/middleware/model_context.py`，核心工具函数在 `chapterflow/agent/messages.py`）。

LangChain 原生的 `create_agent` 遇到只有 `invalid_tool_calls` 而 `tool_calls` 为空的 `AIMessage` 时，会直接认为“没有可执行工具”而提前终止整轮对话！本中间件同时装在主图与子代理图里，负责给每一条畸形调用补发明确的工具错误回执，并把空 `tool_calls` 的那一轮直接打回 `model` 让它重写，防止前端误把半截坏调用当成最终答复。

---

## 2. 功能链路串联

```
模型返回最新一条 AIMessage
   ▼ InvalidToolCallMiddleware.aafter_model(state, runtime)  [@hook_config(can_jump_to=["model"])]
   ├── 无 invalid_tool_calls ─▶ 返回 None，正常往下走
   └── 有 invalid_tool_calls：
          ├── 1. 调 normalize_invalid_tool_calls(original) 补全缺失的 id / name
          ├── 2. 调 invalid_tool_receipts(normalized) 生成 Error ToolMessage 列表
          ├── 分支 A：该 AIMessage 没有合法 tool_calls (not normalized.tool_calls)：
          │      ├── 通过 on_progress 发射 tool_finished(success=False, text="工具参数不完整...")
          │      └── 返回 {"messages": [*norm_if_changed, *receipts], "jump_to": "model"}
          │          ─▶ 直接跳回 ModelCallLimitMiddleware.before_model 重试（受运行次数上限控制）
          └── 分支 B：该 AIMessage 同批还混着合法 tool_calls：
                 └── 仅提交 [*norm_if_changed, *receipts]，不跳回；
                     随后进入 ToolNode 执行合法工具，两者回执都安全配对返回给模型
```

---

## 3. 核心类与函数逐一说明

1. **`InvalidToolCallMiddleware.aafter_model(self, state: ChapterFlowAgentState, runtime: Runtime[RunContext]) -> dict[str, Any] | None`**
   - **人话作用**：检查最后一条 `AIMessage` 是否包含解析失败的工具调用，按情况补回执及触发自愈循环。
   - **输入**：图状态 `state["messages"]` 与 `runtime.context.on_progress`。
   - **输出**：
     - 正常无坏调用：`None`；
     - 纯坏调用：带 `"jump_to": "model"` 的状态更新字典（让 LangGraph 绕过 `tools` 节点直接回模型，**同时此前内层的 `ModelCallLimitMiddleware.after_model` 已经加过计数**，保证不会无限死循环重试）；
     - 混合调用：无 `jump_to` 的状态更新字典，保证坏调用先挂好错误回执再放行有效工具去执行。

---

## 4. 编写过程中的小假设与工程决定

1. **必须放在 `ModelCallLimitMiddleware` 外层（即列表更靠前），否则 `jump_to="model"` 会跳过预算计数**：
   - 在 `create_agent` 中，先列出的中间件在 `aafter_model` 阶段反而**后跑**。把 `InvalidToolCallMiddleware` 放在 `ModelCallLimitMiddleware` 前面，意味着每当模型产出畸形 JSON，`ModelCallLimitMiddleware.after_model` 会先给 `run_model_call_count` + 1，然后才轮到本中间件 `jump_to="model"`，从而严格遵守 `max_iterations` 预算（如 `max_iterations=2` 时最多允许连续修 2 次，第 3 次前会被 `before_model` 拦停）。
2. **混合批次时只补坏回执而不提前打回模型**：保证同一批里模型原本合法调用的 `read_file` 等工具能正常执行并一并返回结果，避免白白浪费已完成工具的推理回合。
3. **主 Agent 与子 Agent 共用同一个中间件类**：`SubagentRunner` 的中间件列表同样挂载了 `InvalidToolCallMiddleware()`，子代理发生参数截断也能自动自愈。
