# 自定义中间件 11：`AskUserMiddleware`

## 1. 一句话定位与改动背景

这是专门护航**交互式结构化多题提问（`ask_user` 卡片暂停/回答/取消/防篡改恢复）**的控制中间件（源码位于 `chapterflow/agent/middleware/lifecycle.py`，配合 `chapterflow/agent/user_input.py` 与 `tools/ask_user.py` 工作）。

**为什么没有用 LangChain 原生的 `HumanInTheLoopMiddleware` 替代它？**  
因为官方的 `HumanInTheLoopMiddleware` 本质是「在模型调高危工具前弹出 同意/拒绝/改参 审批框」，而 ChapterFlow 的 `ask_user` 本身就是一个向用户展示 1–3 道多选题/自由输入框、带答案校验哈希、幂等保存、取消回执和断线防重入的业务控制工具，因此保留自定义中间件 + 原生 `langgraph.types.interrupt()` 才契合产品语义。

---

## 2. 功能链路串联

```
1. 【模型调用前 awrap_model_call】
   └── 通过 _is_enabled(runtime) 判断当前会话是否开启提问（如 Livingbook 必须以 livingbook: 开头且 user_input=True）
       未开启时直接把 ask_user 从 request.tools 列表里剔除，模型根本看不见这个工具。

2. 【模型刚返回 tool_calls 时 aafter_model】 [@hook_config(can_jump_to=["model"])]
   └── 只要该 batch 里夹带了 ask_user，就立刻在前置阶段拦住（赶在 ToolNode 跑任何工具之前）：
       ├── 检查是否关闭了提问权限
       ├── 检查是不是同一批混入了其他工具（例如 [ask_user, write_file]）或带有 invalid_tool_calls
       └── 检查当前是不是还有没调 wait_subagent 回收的后台子代理
       任一不满足 ─▶ 给本批全部工具发 Error ToolMessage，直接 jump_to="model" 打回让模型先整理（write_file 根本不会被执行！）

3. 【通过校验进入 ToolNode -> awrap_tool_call】
   ├── 调 AskUserTool.pause(args, call_id) ─▶ 触发 LangGraph interrupt(...) 挂起图执行
   │      (AgentLoop 捕到 __interrupt__ 抛出 UserInputRequired ─▶ Runtime 转 waiting 状态通知前端弹出卡片)
   └── 用户在前端提交答案并通过 UserInput.save() 唤醒 Command(resume=...)：
          ├── 调 AnswerInput 严格校验答案格式
          └── 返回 ToolMessage(content=canonical({"answers": ...}), additional_kwargs={"user_input": {"request_id": ..., "status": "answered", "answer_hash": ...}})
```

---

## 3. 核心类与函数逐一说明

1. **`AskUserMiddleware.__init__(self, user_input: Any = None, *, subagent_middleware: SubagentMiddleware | None = None)`**
   - **人话作用**：接收 `UserInput` 策略控制器以及同图里的 `SubagentMiddleware` 引用（用来查未回收子代理）。
2. **`_is_enabled(self, runtime) -> bool`**
   - **作用**：查询当前会话 Key 是否满足 `user_input.enabled_for(key)`；若在无 session key 的测试里显式传了 `RunContext(user_input_enabled=True)` 也视为启用。
3. **`awrap_model_call(self, request, handler)`**
   - **输入/输出**：当 `_is_enabled` 为假时，把 `"ask_user"` 过滤出 `request.tools`。
4. **`aafter_model(self, state, runtime)`**
   - **关键保护**：在进入并发 `ToolNode` 前先对含 `ask_user` 的批次做原子性拦截。如果放任进 `ToolNode` 再靠 `awrap_tool_call` 拦截，同一批里的 `write_file` 可能已经被并发跑完了；放进 `aafter_model` 拦截则能做到「一个都不执行」。
5. **`awrap_tool_call(self, request, handler)`**
   - **作用**：只拦截 `name == "ask_user"` 的单工具调用，走 `AskUserTool.pause(...)` 挂起并在恢复时生成带 `answer_hash` 的标准回执。

---

## 4. 编写过程中的小假设与工程决定

1. **必须把混批校验写在 `aafter_model` 而不是 `awrap_tool_call`**：确保与原本 `_ask_user_node` 的行为 100% 一致——混杂 `[ask_user, write_file]` 时 `sandbox.prepares` 必须依然是 `0`（已由 `test_mixed_calls_all_rejected_before_sandbox` 和 `test_lifecycle_middlewares` 实测锁死）。
2. **`AskUserTool` 本身只保留 `pause()` 静态方法与输入 Schema，不再依赖工具自己的 `_arun`**：如果绕过中间件单独调用 `AskUserTool`，它会正常按 `pause()` 中断；主图统一走 `AskUserMiddleware` 负责权限与答案哈希落盘，职责比以前更集中。
3. **`AskUserMiddleware` 需要显式持有一个 `SubagentMiddleware` 引用**：原本两者共享 `runtime.context.subagents`（因为过去是 `AgentLoop._open_run` 创建的）；现在把子代理生命周期全交给了 `SubagentMiddleware`，所以通过构造注入 `subagent_middleware` 让提问前检查依然能实时感知是否有后台子代理未回收。
