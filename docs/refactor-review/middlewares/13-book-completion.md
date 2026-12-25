# 自定义中间件 13：`BookCompletionMiddleware`

## 1. 一句话定位与改动背景

这是 Livingbook 专属的**交卷前整书质检与事务入库闸门**（源码位于 `chapterflow/agent/middleware/lifecycle.py`，核心校验与入库复用 `chapterflow/livingbook/completion.py`）。

只有当会话请求带着 `required_output="book"` 时它才真正插手：哪怕大模型觉得自己已经写完了一章想直接回复用户“好了”，只要书本目录还没通过结构/引用/练习/续写校验并持久化进 `library.sqlite`，本中间件就会把它的草稿回复藏起来（标为 `completion_candidate`），塞入具体问题报告打回 `model` 返工；只有校验并 `save_book()` 成功落地，才真正放行结束！

---

## 2. 功能链路串联

```
模型想给出纯文本结束回答 (无 tool_calls 且无 invalid_tool_calls)
   ▼ BookCompletionMiddleware.aafter_model(state, runtime)  [@hook_config(can_jump_to=["model", "end"])]
   ├── 1. 若 state.get("required_output") 为空（普通聊天或已切换为非交书回合）─▶ 直接 return None 放行
   │
   └── 2. 若 required_output == "book"：
          调用 await self.completion.finish(state, cfg, on_progress=on_progress)
             │
             ├── 【分支 A：书稿不合格 status == "repair"】
             │      将刚返回的草稿 AIMessage 标为 chapterflow_internal="completion_candidate"（对读者聊天记录隐藏）
             │      ├── 若 run_model_call_count >= max_iterations（预算用光）：
             │      │      设置 completion_status="failed" + 预算耗尽消息 ─▶ jump_to="end"
             │      └── 仍有剩余预算：
             │             追加自动校验反馈 HumanMessage (book_validation) ─▶ jump_to="model" 返工修复
             │
             └── 【分支 B：校验通过且 save_book 成功 status == "complete"】
                    清理最后一条消息上可能存在的 chapterflow_internal 标记
                    提交 completion_status="complete" 与 completion_result ─▶ 正常往下退出图

【图退出兜底 aafter_agent(state, runtime)】
   └── 若因外力/模型步数超限（ModelCallLimitMiddleware.before_model 直接跳 end）导致图结束时
       required_output 仍存在且 completion_status != "complete" ─▶ 强制补记 completion_status="failed"
```

---

## 3. 核心类与函数逐一说明

1. **`BookCompletionMiddleware.__init__(self, completion: BookCompletion, *, max_iterations: int)`**
   - **人话作用**：绑定领域 `BookCompletion` 验收器与当前允许的最大模型调用次数。
2. **`aafter_model(self, state, runtime) -> dict[str, Any] | None`**
   - **输入**：`state`（含 `required_output`、`completion_base_revision`、`sandbox`、`run_model_call_count`）、`runtime.context.on_progress` 与 `runtime.config`。
   - **核心细节**：
     - 构造传递给 `completion.finish` 的 `cfg` 时会通过 `setdefault("thread_id", _session_key(runtime))` 保证沙箱或书库定位不出错；
     - 只有在模型已经没有任何待调用工具时才出手检验，模型还在调用 `write_file` / `edit_file` / `write_todos` 时保持零干扰；
     - 若返工过程中直接用 `max_iterations` 用光了本轮步数，果断在这里终止，不会让无意义的 `jump_to="model"` 再多兜一圈去撞 `ModelCallLimitMiddleware.before_model`。
3. **`aafter_agent(self, state, runtime) -> dict[str, Any] | None`**
   - **人话作用**：防止模型一直狂调工具直到触发 `ModelCallLimitMiddleware.before_model` 强行跳转 `end` 时（那条路径绕过了 `after_model`），状态里 `completion_status` 还是 `None`。通过 `after_agent` 兜底保证最终状态一定精确反映 `"failed"`。

---

## 4. 编写过程中的小假设与工程决定

1. **必须放在主图中间件列表最外层（第 1 位，仅当 `completion is not None` 时才挂载）**：
   - 在 `after_model` 逆序执行链中，第 1 位代表**最后一个审查官**：排在 `ModelCallLimitMiddleware` 之后确保 `run_model_call_count` 已加一；排在 `SubagentMiddleware` 之后确保后台子任务已收集；排在 `InvalidToolCallMiddleware` 之后确保不会拿着残破调用做验收。
2. **仅向用户隐藏被驳回的草稿（`"completion_candidate"`），最终合格答复绝不加该标记**：沿用 `BookService.messages()` 对 `chapterflow_internal` 的过滤约定，读者看到的历史永远是「用户指令 → 最终确认已交付」，不会看到中间半成品草稿与程序校验反馈。
3. **假设崩溃重开后幂等恢复的断点节点名是 `("BookCompletionMiddleware.after_model",)`**：如果 `completion.finish()` 在 `save_book` 提交之后、Checkpoint 写入之前遭遇进程崩溃（测试 `test_commit_then_crash_before_checkpoint_is_idempotent_on_reopen` 验证了这一场景），SQLite 会准确停在 `next=("BookCompletionMiddleware.after_model",)`，重开恢复时会重跑 `after_model` 而不重调模型。
