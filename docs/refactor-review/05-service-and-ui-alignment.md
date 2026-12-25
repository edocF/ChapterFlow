# 05. 服务层与前端进度对齐

## 1. 一句话定位与改动背景

这一步只动了两个很小的点，却保证整套交互体验前后无缝衔接：后端的 `BookService.execution()` 优先从原生状态 `state["todos"]` 读取待办计划，前端时间线组件 `ExecutionProgress.tsx` 给内置工具名 `write_todos` 配上中文标签「更新计划」。

因为我们用 LangChain 内置的 `TodoListMiddleware` 换掉了原来的 `TodoWriteTool`，工具名从 `todo_write` 变成了 `write_todos`，且最新计划除了出现在消息里，还直接持久化在图状态 `snapshot.values["todos"]` 上。如果服务层和前端不顺手兼容这两个细节，书本工作区页签在断线恢复或实时运行期间就会显示原始英文工具名或丢失 Todo Dock。

---

## 2. 功能链路串联

```
模型调用 write_todos({"todos": [...]})
   ├── 实时路径：ProgressMiddleware.awrap_tool_call
   │      └── 发出 SSE 事件: tool_started("write_todos") ─▶ todo/write(todos=[...]) ─▶ tool_finished("write_todos")
   │      └── 前端 ExecutionProgress.tsx: tools["write_todos"] 映射显示为「更新计划」并折叠展示 TodoChange diff
   │
   └── 刷新/恢复查询路径：GET /books/{book_id}/execution ─▶ BookService.execution()
          ├── 若当前线程正在运行 (own is not None) ─▶ 优先读 Turn 实时 todos
          ├── 否则若图状态已有 state["todos"]     ─▶ 直接读 snapshot.values.get("todos")
          └── 兜底历史遗留 Checkpoint             ─▶ 调 todos.latest_plan(messages) 解析 todo_write / update_todos
```

---

## 3. 核心类与函数逐一说明

### 3.1 `BookService.execution(self, book_id, *, can_execute)`（`chapterflow/livingbook/service.py`）

- **人话作用**：给前端返回当前书本的执行概况（有没有在跑的任务、有没有待回答问题、当前 Todo 列表、能不能点继续）。
- **输入**：`book_id` 与路由层传入的 `can_execute`（是否配置了有效模型且可启动任务）。
- **改动细节与输出**：在组装 `"todos"` 字段时，按优先级取值：
  1. 活跃 `Turn` 缓存的 `own.todos`；
  2. `info.snapshot.values.get("todos")`（原生 `TodoListMiddleware` 维护的最新状态）；
  3. `latest_plan(info.snapshot.values.get("messages", []))`（兼容旧版本存下来的 `todo_write` / `update_todos` 消息记录）。

---

### 3.2 `ExecutionProgress.tsx`（`ui/src/components/reading/ExecutionProgress.tsx`）

- **常量 `tools` & 辅助函数 `toolLabel(name: string) -> string`**：
  - **人话作用**：把后端 SSE 流推过来的技术工具名翻译成人看得懂的中文动词短语（否则默认会显示成 `"调用 write_todos"`）。
  - **改动**：在保留原有 `todo_write: "更新计划"`（兼容回放老日志）的基础上，新增 `write_todos: "更新计划"`。
  - **同步验证**：在 `ExecutionProgress.test.tsx` 中已将工具事件流用例更新为 `write_todos` 并新增「更新计划」可见性断言，前端类型检查、全量测试与生产构建均已重新编译打包进 `ui/dist`。

---

## 4. 编写过程中的小假设与工程决定

1. **新老事件与状态共存，不做历史数据迁移脚本**：前端保留 `todo_write`，后端保留 `_written()` 对 `todo_write` / `update_todos` 的只读兼容，代价只是 10 行不到兼容代码，却省掉了写 SQLite Checkpoint 数据迁移脚本的风险。
2. **注意 `BookService.execution()` 中 `snapshot.values.get("todos")` 对空列表 `[]` 的处理**：因为使用了 `values.get("todos") or latest_plan(...)`，如果模型刻意把计划清空为 `todos: []`，`[]` 为 falsy 会顺延查 `latest_plan`，而 `latest_plan` 也会从最后一条 `write_todos` 解析出 `[]`，最终结果同样是 `[]`（二者一致）；不过如果你以后想区分「从未建过计划（`None`）」与「显式清空（`[]`）」，可以把 `or` 改成先判断 `"todos" in snapshot.values and snapshot.values["todos"] is not None`。
