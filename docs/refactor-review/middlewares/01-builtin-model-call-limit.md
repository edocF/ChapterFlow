# 原生中间件 01：`ModelCallLimitMiddleware`

## 1. 一句话定位与改动背景

这是 LangChain 1.5 自带的**模型调用预算守门员**：在每次准备发请求给大模型前检查这一轮已经调了多少次，一旦达上限就强制收手；每次模型返回后把计数加一。

它完全替代了原来我们在 `graph.py` 和 `loop.py` 里自己维护的 `AgentState.iterations` 字段、`route_after_model` 路由判断以及 `_finish_limit_node` 节点。

---

## 2. 功能链路串联

```
__start__ (或上一轮 tools 返回)
   │
   ▼ abefore_model (ModelCallLimitMiddleware.before_model)
   ├── run_model_call_count < max_iterations ─▶ 放行，进入 model 节点调大模型
   │                                              │
   │                                              ▼ aafter_model (ModelCallLimitMiddleware.after_model)
   │                                              └── run_model_call_count + 1，thread_model_call_count + 1
   │                                                  (必须在 InvalidToolCall / BookCompletion 的 after_model 之前跑!)
   │
   └── run_model_call_count >= max_iterations ─▶ 插入 AIMessage("Model call limits exceeded: run limit (N/N)")
                                                 直接 jump_to="end" 结束本轮图执行
                                                 (若 required_output="book"，随后由 BookCompletionMiddleware.aafter_agent 补写 completion_status="failed")
```

---

## 3. 核心类与配置逐一说明

- **构造位置**：`AgentLoop._build_graph()`（`chapterflow/agent/loop.py`）和 `SubagentRunner.__init__()`（`chapterflow/agent/subagent.py`）。
- **使用配置**：
  ```python
  ModelCallLimitMiddleware(run_limit=self.max_iterations, exit_behavior="end")
  ```
- **状态扩展（`ModelCallLimitState` 自动合入 `ChapterFlowAgentState`）**：
  - `run_model_call_count`：`UntrackedValue + PrivateStateAttr`，每次调用 `ainvoke()` 自动从 `0` 开始记，在单次运行内对 `after_model` 节点可见，图结束后自动清零且不污染返回值。
  - `thread_model_call_count`：持久累计该线程累计调过多少次模型。
- **关键钩子**：
  - **`abefore_model(state, runtime)`**：若 `run_count >= run_limit`，由于设了 `exit_behavior="end"`，它不抛异常，而是追加一条 `Model call limits exceeded: ...` 的 `AIMessage` 并返回 `jump_to="end"`。
  - **`aafter_model(state, runtime)`**：返回 `{"thread_model_call_count": +1, "run_model_call_count": +1}`。

---

## 4. 编写过程中的小假设与工程决定

1. **刻意把它放在 `InvalidToolCallMiddleware`、`AskUserMiddleware`、`SubagentMiddleware` 和 `BookCompletionMiddleware` 的内层（即列表更靠后的位置）**：
   - **原因**：`create_agent` 对 `aafter_model` 是**逆序（从内到外）**执行的。把它放在这几个中间件后面，就能保证模型每次返回后**最先**把 `run_model_call_count` 加一；当外层的 `InvalidToolCallMiddleware` 跳回 `"model"` 或 `BookCompletionMiddleware` 判断预算是否耗尽时，看到的永远是已经加过 1 的准确次数，不会因为 `jump_to="model"` 跳过计数而死循环！
2. **主图与子图均采用 `exit_behavior="end"` 而不是 `"error"`**：
   - 当纯对话到达步数上限时，正常收尾给用户返一条文本说明比直接 500 崩溃体验更好；
   - 对于主图的 `required_output="book"`，`BookCompletionMiddleware.aafter_agent` 会在图走到 `end` 时检查 `completion_status != "complete"` 并自动标成 `"failed"`，再由 `AgentLoop._final_content` 抛出明确失败异常；
   - 对于子代理 `SubagentRunner.run()`，会识别前缀 `"Model call limits exceeded:"` 并翻译回原项目文案 `MODEL_LIMIT_RESULT`。
3. **仅配置 `run_limit`，不设 `thread_limit`**：同一本书的多轮续章会话需要一直聊下去，只需要限制单轮请求防死循环，不应限制整本书生命周期内的总对话次数。
