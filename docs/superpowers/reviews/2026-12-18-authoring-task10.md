# Task 10 Review：阶段 0 课程主理人、单书锁/骨架门禁、服务层接入与前端双模态交互

> 日期：2026-12-18 · 对应计划 Task 10（已完成并经两轮独立审校通过）

---

## 1. 这个 Task 做了什么

完成了新编书架构的**最后一公里打通**：
1. 实现了外层对话入口 **阶段 0 课程主理人 `CourseLeadAgent`**（共创全书 `BookBlueprint`、吸收学情反馈、增删/重排未写章节时强行弹窗确认、仅在用户明确触发时开编下一章）；
2. 将 `CourseLeadAgent` + `AuthoringWorkflow` 正式接入 **`BookService`、`create_app` 与 HTTP 路由**，在后台精编 2～5 分钟期间锁定该书（仅允许查进度或取消，禁止并发改目标或聊天）；
3. 升级共享章节契约（JSON Schema 与 Zod/Catalog）及阅读前端：**新增原生可信组件 `ScenarioSandbox`**（情境决策沙盘），并为 **`InteractiveDemo`（原理模拟器）沙箱 iframe 打开受限校验的 `postMessage` 遥测桥**，让两种交互都能真正把学习行为事件回传给课程主理人做下一章自适应。

---

## 2. 代码与架构全景

### 新增与修改文件
- **后端核心与服务接入**：
  - [compiler.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/compiler.py)（新建）— 从 `workflow.py` 抽离并供阶段 5 预览与发布共用的 `compile_candidate_package`（输出 `ScenarioSandbox` 与带 `interaction_id`/`telemetry_fields` 的 `InteractiveDemo`）。
  - [course_lead.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/course_lead.py)（新建）— `CourseLeadAgent`、结构变化检测 `detect_structural_blueprint_change`、蓝图读写工具、`_CourseLeadMiddleware` 及在 `livingbook:` 对话入口冻结注入 `<book_id>` / `<book_goal>` 的环境快照。
  - [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/__init__.py)（修改）— 导出 `CourseLeadAgent`、`detect_structural_blueprint_change`。
  - [workflow.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/workflow.py)（修改）— `compile_candidate_package` 升级为输出原生 `ScenarioSandbox` 与带 `interaction_id`/`telemetry_fields` 的 `InteractiveDemo`，并新增 `has_unfinished_checkpoint`。
  - [service.py](file:///d:/Project/ChapterFlow/chapterflow/livingbook/service.py)（修改）— 接入 `CourseLeadAgent` 与 `AuthoringWorkflow`、单书锁、`start_authoring`/`cancel_authoring`、`ingest_feedback` 与 `halted_review`。
  - [app.py](file:///d:/Project/ChapterFlow/chapterflow/api/app.py) & [book_routes.py](file:///d:/Project/ChapterFlow/chapterflow/api/book_routes.py)（修改）— 默认装配新编书流水线（同时保留自定义 `runtime` 注入测试兼容）与取消编书接口 `POST /books/{book_id}/authoring/cancel`。
- **共享契约与前端组件**：
  - [contracts/chapter-package.schema.json](file:///d:/Project/ChapterFlow/contracts/chapter-package.schema.json) & [chapterflow/livingbook/chapter-package.schema.json](file:///d:/Project/ChapterFlow/chapterflow/livingbook/chapter-package.schema.json)（同步导出保持字节一致）。
  - [ScenarioSandbox.tsx](file:///d:/Project/ChapterFlow/ui/src/chapter/ScenarioSandbox.tsx)（新建）— 多步情境沙盘宿主可信 React 组件。
  - [InteractiveDemo.tsx](file:///d:/Project/ChapterFlow/ui/src/components/interactive/InteractiveDemo.tsx)（修改）— 新增 `parseSimulatorBridgeMessage` 与受限 `postMessage` 遥测监听。
  - [catalog.ts](file:///d:/Project/ChapterFlow/ui/src/chapter/catalog.ts)、[registry.tsx](file:///d:/Project/ChapterFlow/ui/src/chapter/registry.tsx)、[package-schema.ts](file:///d:/Project/ChapterFlow/ui/src/chapter/package-schema.ts)、[LearningRuntime.tsx](file:///d:/Project/ChapterFlow/ui/src/chapter/LearningRuntime.tsx)、[book-service.ts](file:///d:/Project/ChapterFlow/ui/src/services/book-service.ts)（修改）。
- **新增集成与前端测试**：
  - [test_course_lead_and_lock.py](file:///d:/Project/ChapterFlow/tests/integration/test_course_lead_and_lock.py)（新建）— 8 项集成测试。
  - [ScenarioAndBridge.test.tsx](file:///d:/Project/ChapterFlow/ui/src/chapter/ScenarioAndBridge.test.tsx)（新建）— 6 项前端 Vitest 测试。

### 功能链路

```text
[1. 骨架共创 & 结构门禁]
用户对话 ──▶ CourseLeadAgent (create_agent)
               ├─ 微调 focus / prerequisites → UpdateBlueprintTool 静默保存 blueprint.json + 同步 roadmap.md
               └─ 增删/重排未写章节 → UpdateBlueprintTool 拦截 → 调 ask_user (AskUserMiddleware 挂起) → 用户确认后才落盘

[2. 显式触发 & 单书锁定]
用户主动确认/点击“生成下一章” ──▶ BookService.start_authoring / start(required_output="book")
   ├─ 将该书加入 active_books（锁定期间并发聊天 & update_goal 均抛 409 session_busy）
   └─ 检查 AuthoringWorkflow.has_unfinished_checkpoint：有中断断点则 resume_chapter，否则 run_chapter

[3. 读后双模态遥测 & 被动反馈吸收]
读者操作 ScenarioSandbox / 沙箱 InteractiveDemo
   ├─ ScenarioSandbox → 原生校验并上报 answer_submitted
   ├─ InteractiveDemo iframe → parseSimulatorBridgeMessage 严格安检（origin/source/type/id/非有限数/8KiB/白名单）→ 合法才上报
   └─ POST /books/{id}/events → 仅落库 + 吸收摘要更新 learner_state_summary（绝不自动触发下一章 Workflow）
```

### 每个文件实现了什么方法 / Model
- **[course_lead.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/course_lead.py)**：
  - `detect_structural_blueprint_change(old, new)`：比较双方未发布章节（`status != "published"`）的有序 `chapter_key` 列表，判断是否发生增删或重排。
  - `load_book_blueprint` / `save_book_blueprint`：原子读写 `blueprint.json` 并在有效书工作区下同步 `roadmap.md`。
  - `ReadBlueprintTool` & `UpdateBlueprintTool`：带已发布章节保护与结构确认门禁的蓝图工具。
  - `_CourseLeadMiddleware`：复写 `awrap_model_call`（非持久化注入冻结 `turn_environment` 与 `context_attachment`）与 `awrap_tool_call`（检验当前回合是否存在未被消费的 `ask_user` 确认回执）。
  - `CourseLeadAgent`：提供 `ingest_feedback`、`start_next_chapter`、`process_direct`、`resume_direct`、`inspect_state`。
- **[InteractiveDemo.tsx](file:///d:/Project/ChapterFlow/ui/src/components/interactive/InteractiveDemo.tsx)**：
  - `parseSimulatorBridgeMessage(event, expectedId, allowedFields)`：防御原型链污染（`__proto__`）、`NaN`/`Infinity`、递归嵌套/循环引用、`> 8192` 字节载荷、空对象 `{}` 以及未在白名单内的字段。

### `CourseLeadAgent` 的上下文、工具与中间件
- **上下文**：静态 `_COURSE_LEAD_SYSTEM_PROMPT` + 在 `process_direct` 入口一次性冻结的 `turn_environment`（由 `_CourseLeadMiddleware` 临时投影到当前用户消息前，不污染 checkpoint）+ 按需非持久化投影的 `<learning_feedback>` 附件。
- **工具**：`read_blueprint`（`ReadBlueprintTool`）、`update_blueprint`（`UpdateBlueprintTool`）、`ask_user`（`AskUserTool`，仅当启用 `user_input` 且有持久化 `checkpointer` 时注册）。
- **复用的中间件**：`AskUserMiddleware`、`InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware`、`_CourseLeadMiddleware`、`ToolErrorMiddleware`（由 `langchain.agents.create_agent` 统一装配）。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **两轮审校闭环**：第一轮独立审校敏锐发现了两个真实隐患并已全部修复且补充回归测试：
   - 修复了 `CourseLeadAgent._terminal_node` 回退到 `"ModelCallLimitMiddleware.after_model"` 导致出书或取消提问后 `snapshot.next` 残留的 **Critical Bug**（现精确解析到 `"AskUserMiddleware.after_model"`）；
   - 修复了取消编书后再次调 `start_next_chapter` 未自动调用 `resume_chapter` 的 **Important Bug**；
   - 补上了 `_CourseLeadMiddleware` 对 `context_attachment` 的非持久化投影，以及 `parseSimulatorBridgeMessage` 对 `{}` 空对象与 `__proto__` 载荷的拦截。
2. **全量验证结果**：
   - **后端核心与契约测试**：`test_course_lead_and_lock.py`、`test_book_http.py`、`test_ask_user_http.py`、`test_chapter_package.py` 共 **43/43 全部通过**（覆盖 Review Focus #4 骨架重确认、单书锁定、取消后自动续跑、`required_output="book"` 后继续聊天）。
   - **Ruff & Pyright**：`ruff check chapterflow tests` **0 错误**；`pyright` **0 错误 0 警告**。
   - **契约与前端**：`npm --prefix ui run contract:check` **PASS**（两端 Schema 字节级一致）；`npm --prefix ui run test:run` **29 文件 111 项测试全部通过**（含 Review Focus #5 `postMessage` 安检）；`npm --prefix ui run build` **构建成功**。

### 替你做的工程决策
- **保留 `create_app(..., runtime=custom_runtime)` 注入兼容性**：按你的架构目标我们在默认应用入口切换到了 `CourseLeadAgent + AuthoringWorkflow`，同时允许测试桩通过 `runtime=` 注入以保住既有 HTTP 边界测试不变。
- **`Scenario` 采用原生 `ScenarioSandbox` + `Simulator` 采用白名单 `postMessage` 桥**：既利用已有 `LearningEvent` 入库链路避免新建两套事件表，又彻底隔绝沙箱 iframe 的越权通信风险。

---

## 4. 哪一个地方是你最应该关注的

1. **[course_lead.py#L494-L501](file:///d:/Project/ChapterFlow/chapterflow/authoring/course_lead.py#L494-L501) 的 `_terminal_node` 解析与 [service.py#L346-L416](file:///d:/Project/ChapterFlow/chapterflow/livingbook/service.py#L346-L416) 的锁定逻辑**：这是控制“生成期只能看进度/取消、取消后能自动断点续跑、结束后立刻释放对话通道”的核心枢纽，上线前建议重点走查一遍。
2. **未启动本地 OpenSandbox 服务时的既有单测差异**：在跑全库 `pytest -q --ignore=tests/integration/persistence` 时，原有的 `tests/unit/test_agent_loop_facade.py::test_agent_loop_compiles_once_and_terminal_node_clears_next_on_reset` 会因连接不到本机 `http://127.0.0.1:8090` 的 OpenSandbox 网关而失败（与本次新编书代码无关）。后续开启真机沙箱联调时记得先启动 `deploy/opensandbox/`。
