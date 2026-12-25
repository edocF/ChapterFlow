# 自定义中间件 05：`ToolFoldingMiddleware`

## 1. 一句话定位与改动背景

这是专为**守住长对话 Prompt Caching 命中率**而保留的状态化批量压缩中间件（源码位于 `chapterflow/agent/middleware/model_context.py`）。

当长研究对话的上下文 Token 超过阈值（如 `trigger_tokens`）时，它会按完整批次把早期大块成功的工具输入/输出（如长网页、大段代码读写）临时投影成带 `[Folded result: read_folded_result(result_id=...)]` 的紧凑摘要，并把已折叠批次的 Receipt ID 持久化记在 `state["folded_results"]` 里，**绝不删改 Checkpoint 里的原文**，大模型需要核对细节时还能调 `read_folded_result` 分页查回来。

**为什么不用 LangChain 原生的 `ContextEditingMiddleware`（`ClearToolUsesEdit`）替代它？**  
因为实测源码证实 `ClearToolUsesEdit` 是无状态的：每次超出阈值就向前滑动 `keep` 窗口，导致**长对话每一轮都在变动历史前缀、每一轮都击穿缓存重算全量 Token**，且丢失原文无法回读。这是完全违背 `AGENTS.md` 工程约束的。

---

## 2. 功能链路串联

```
模型请求进入 ToolFoldingMiddleware.awrap_model_call(request, handler)
   │
   ├── 1. 若未启用（无 Checkpointer 或 policy.enabled == False）─▶ 直接透传 handler(request)
   │
   ├── 2. 读取上次已经固定的折叠清单 previous = state.get("folded_results", [])
   │
   ├── 3. 调 chapterflow/agent/folding.py::fold_history(messages, previous, policy)
   │      ├── 对 previous 里已登记的老批次：继续按同样方式稳定投影（绝不抖动）
   │      └── 若总量超 trigger 且能凑出 >= min_savings 收益的新批次（同时保护最近 keep_batches 批与错误结果）：
   │             把这些新批次投影并追加进 updated 列表
   │
   ├── 4. 把投影后的 folded_messages 发给下层 handler(request.override(messages=...))
   │
   └── 5. 模型返回后，若 updated != previous：
          通过 ExtendedModelResponse(model_response=..., command=Command(update={"folded_results": updated}))
          把新批次 ID 一次性写入持久化图状态，下一轮和断点恢复都按同一批 ID 保持前缀不变
```

---

## 3. 核心类与函数逐一说明

1. **`ToolFoldingMiddleware.__init__(self, policy: ToolFoldingConfig, *, enabled: bool = True)`**
   - **人话作用**：接收折叠策略参数与总开关（主图有持久化 `checkpointer` 且配置开启时 `enabled=True`）。
   - **细节**：`AgentLoop.tool_folding` 的 setter 会直接修改 `self._folding_mw.policy`，方便运行时或集成测试动态调整阈值。
2. **`awrap_model_call(self, request, handler) -> ModelResponse | AIMessage | ExtendedModelResponse`**
   - **输入**：上层 `ContextPromptMiddleware` / `WebResultMiddleware` 传下来的消息列表及当前 `state["folded_results"]`。
   - **输出**：
     - 如果没触发新批次折叠：直接返回 `handler(...)` 的结果；
     - 如果新增了折叠批次：用 `ExtendedModelResponse` 顺带把 `{"folded_results": updated}` 提交进 LangGraph 状态。

---

## 4. 编写过程中的小假设与工程决定

1. **利用 `ExtendedModelResponse` + `Command(update={"folded_results": updated})` 省掉额外的 `aafter_model` 节点**：
   - **好处**：不需要在实例字典里靠内存 key 暂存本次折叠了哪些 ID，也没有并发会话串数据或节点切换后内存丢失的风险；状态更新跟着本次模型节点原生提交。
2. **明确排在 `WebResultMiddleware` 内层、`InspectImageMiddleware` 外层**：
   - 这样先做网页超大摘要裁剪，再基于裁剪后的真实长度估算 Token 决定是否折叠（避免把刚被网页摘要压到 6KB 以内的结果误判成超大输入），最后才把本轮待看的图片转成多模态消息块。
3. **非持久化会话（`checkpointer is None`）自动关闭折叠**：因为没有检查点时无法安全注册依赖 `inspect_state` 回读原文的 `ReadFoldedResult` 工具，关闭折叠可以避免模型收到「去调 `read_folded_result` 却没有该工具」的死胡同。
