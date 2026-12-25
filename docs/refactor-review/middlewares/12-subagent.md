# 自定义中间件 12：`SubagentMiddleware`

## 1. 一句话定位与改动背景

这是主 Agent 体内管理**只读后台子代理群组生命周期与强制领回结果**的调度中间件（源码位于 `chapterflow/agent/middleware/lifecycle.py`，配合 `chapterflow/agent/subagent.py`）。

以前在旧代码中，`AgentLoop` 每次执行 `process_direct` 或 `resume_direct` 时都要在 `_open_run` 里现创建一个 `ToolRegistry` 把 `SpawnSubagentTool(group)` 和 `WaitSubagentTool(group)` 重新注册一遍，然后在 `_agent_node` 第 254 行手工注入 `wait_subagent` 调用。现在由 `SubagentMiddleware` 全部接管——主图只需要在初始化时编译一次，全生命周期无限复用！

---

## 2. 功能链路串联

```
1. 【一次图执行开始 abefore_agent】
   └── 用 runner_factory() 建好本轮专用的 SubagentGroup，按 session_key 登记在 self._groups
       （若外部测试通过 RunContext(subagents=...) 显式注入了替身 group，则借用但不越权关闭它）

2. 【当工具需要执行 awrap_tool_call】
   └── 原地往 request.runtime.config["configurable"]["subagents"] 放入当轮 active group
       ──▶ 无状态工具 SpawnSubagentTool / WaitSubagentTool 从里取出 group 启动或等待子任务

3. 【模型返回且没再调用任何工具 aafter_model】 [@hook_config(can_jump_to=["tools"])]
   └── 检查 active_group.uncollected_ids 是否还有在后台跑/刚跑完但主模型忘了 wait 的任务：
       └── 若有 ─▶ 把刚生成的结束型 AIMessage 改写为：
                   content="Collecting background sub-agent results before the final answer."
                   tool_calls=[wait_subagent(task_id=...) for task_id in uncollected_ids]
                   返回 {"messages": [patched], "jump_to": "tools"} 强迫主图先去领回结果再答复用户

4. 【图退出或异常中止 aafter_agent】
   └── 保证执行 await group.close()（cancel 所有未完成子任务并 gather 干净），防止留下孤儿协程
```

---

## 3. 核心类与函数逐一说明

1. **`SubagentMiddleware.__init__(self, runner_factory: Callable[[], SubagentRunner])`**
   - **人话作用**：接收一个按需生成只读子代理执行器的工厂函数（`AgentLoop._make_subagent_runner`）。
2. **`active_group(self, runtime) -> SubagentGroup | None`**
   - **人话作用**：优先取测试/外部注入的 `runtime.context.subagents`，否则从本中间件的 `self._groups` 取出当前会话对应的活跃群组；同时提供给 `AskUserMiddleware` 查询是否有未回收子代理。
3. **`abefore_agent(self, state, runtime)` & `aafter_agent(self, state, runtime)`**
   - **输入/输出**：分别在每次 `ainvoke` 入口建群组、出口统一清理回收。注意用 `(group, owned)` 元组标记所有权，不误关外部传入的替身。
4. **`awrap_tool_call(self, request, handler)`**
   - **作用**：给 `SpawnSubagentTool` / `WaitSubagentTool` 注入 `configurable["subagents"]`。
5. **`aafter_model(self, state, runtime)`**
   - **作用**：在模型企图给出最终回复（`tool_calls` 与 `invalid_tool_calls` 都空）时拦截查漏，若有 `uncollected_ids` 则用相同的 `message.id` 改写最后一条 `AIMessage` 并直接跳向 `"tools"` 执行回收。

---

## 4. 编写过程中的小假设与工程决定

1. **用 `dict[session_key, (group, owned)]` 存活跃群组而不是用 `ContextVar`**：
   - LangGraph 在跑每一个图节点时都会用 `asyncio.create_task` 复制一份上下文；在 `abefore_agent` 里用 `ContextVar.set(...)` 修改，下一个节点根本看不到新值。而 chapterflow 主路径本来就由 `SessionGuard` 保证同一 `session_key` 严格单活串行，按 `session_key` 存入 `self._groups` 简单且绝对跨节点可见。
2. **明确排在 `BookCompletionMiddleware` 内层（列表中排在它后面）**：
   - 因为 `aafter_model` 逆序执行：如果模型一边在后台挂着搜资料子代理，一边打算直接交书结束，必须先由 `SubagentMiddleware.after_model` 拦下来去 `wait_subagent` 拿全资料，再走外层的 `BookCompletionMiddleware.after_model` 做整书合格校验，绝不会拿残缺状态误判交卷失败。
3. **`_terminal_node` 说明**：当没有启用 `BookCompletionMiddleware`（通用对话模式）时，`SubagentMiddleware.after_agent` 就是整个图最外层的退出节点。
