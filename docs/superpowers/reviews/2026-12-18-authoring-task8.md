# Task 8 Review：阶段 5 — 双路独立盲审门禁、定向溯源路由与分层上限兜底

> 日期：2026-12-18 · 对应计划 Task 8（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

实现了整个制书闭环最关键的质量守门员——**阶段 5（双路独立盲审门禁 + 定向返修路由 + 分层上限兜底）**，专门消灭单 Agent “自写自审的知识的诅咒”。

按照你的裁决，本阶段**不包含独立的事实核查 Agent**，而是让两位背景完全隔离的盲审员并行把关：
1. **模拟目标水平读者 Agent**：拿着读者起点画像 + **剥离掉所有标准答案与提示**的成品章节闭卷试读，专门抓“超出基础的跳步”、“毫无直觉的假互动”以及“不用读正文就能蒙对的选择题”，并闭卷挑战阶段 2 预埋的隐藏迁移题。
2. **整章视觉与版式审阅 Agent**：先跑 `PlaywrightRenderWorker.render_chapter` 拿到真实 `ui/` 渲染的亮/暗双色长截图与运行时报错，检查要点显性度、文字墙、溢出破版和交互报错。

审校不通过时，状态机精确路由回最小责任阶段（最多 2 轮）；满 2 轮仍过不了时，严格按**“核心教学/跳步宁缺毋滥暂停发布 vs 非关键交互故障降级静态说明发布”**的分层策略收口。

---

## 2. 代码与架构全景

### 新增与修改文件
- [review.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/review.py)（新建）— 双路盲审节点、`ReviewReport` 聚合、`_strip_assessment_answers` 答案脱敏、`_degrade_failing_widgets` 组件降级及 `route_after_review` 条件路由。
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/__init__.py)（修改）— 导出 `make_review_node` 与 `route_after_review`。
- [test_stage_review.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_review.py)（新建）— 7 项单元测试（涵盖 Review Focus #3 共存暂停、按组件精准失效、满 2 轮降级、盲审答案脱敏隔离与渲染报错兜底）。

### 功能链路

```text
LangGraph 进入 review_node(state, config)
   ├─ 并行启动双路盲审 (asyncio.gather，各自独立 thread_id + InMemorySaver，完全看不到阶段 1~3 草稿)：
   │     ├─ ① SimulatedReader Agent（输入：learner_profile + 去答案版 candidate_chapter + hidden_transfer_task）
   │     └─ ② VisualLayoutCritic Agent（先调 render_worker.render_chapter 截亮/暗图 + 收集报错 → 审查结构与截图）
   │           └─ 若页面有 page_errors / console_errors 且未报 blocker → 确定性补一条 visual blocker
   ├─ 聚合 ReviewReport：
   │     ├─ 无 blocker 且 transfer_passed=True → publication_decision="publish" → 路由 "publish"
   │     ├─ 有问题且 revision_round < 2：
   │     │     ├─ 按上游优先级择一路由：research > architect > author > interactive > editorial
   │     │     ├─ 调用 ArtifactStore.invalidate_from(...) 仅精准清理受影响小节/组件及下游产物
   │     │     └─ revision_round + 1，发射 review_round 事件 → 路由目标返修阶段
   │     └─ 有问题且 revision_round >= 2（已达上限）：
   │           ├─ 存在任何非 interactive 阻断项 或 transfer_passed=False → "halt"（发射 publication_halted，绝不降级放行）
   │           └─ 仅 interactive 组件故障且迁移通过 → 降级为静态 PitfallBox + warnings → "degrade_and_publish" → "publish"
```

### 每个文件实现了什么方法 / Model
- **新增内部校验 Model**（[review.py#L147-L174](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/review.py#L147-L174)）：`_ReaderFinding`、`_ReaderCriticOutput`、`_VisualFinding`、`_VisualCriticOutput`、`_JsonDictDoc`。
- **主要函数**（[review.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/review.py)）：
  - `make_review_node(reader_model, visual_model, render_worker, artifact_root, inspect_tool=None)`：构造阶段 5 节点。
  - `route_after_review(state)`：LangGraph 条件边路由函数，返回 `"research" | "architect" | "author" | "interactive" | "editorial" | "publish" | "halt"`。
  - `_strip_assessment_answers(candidate_chapter)`：深拷贝后递归剥离 `answer`、`correct_*`、`rubric*`、`diagnostic_*`、`hint*`、`explanation` 与 `Hint` 块，同时保留交互沙盘 DSL 不动，确保模拟读者无法偷看答案。
  - `_append_deterministic_render_blocker(...)`：把真机捕获的 `page_errors`/`console_errors` 确定性转化为阻断项（优先定位到报错里出现的 `component_id`）。
  - `_degrade_failing_widgets(...)`：把故障的 `InteractiveSimulator` / `InteractiveScenario` 替换成带 `expected_insight` 的静态 `PitfallBox` 并附加警告。

### 该阶段 Agent 的上下文、工具与中间件

| 盲审角色 | 上下文隔离与输入 | 工具 | 复用的中间件（通过 `build_stage_agent`） |
| :--- | :--- | :--- | :--- |
| **模拟目标水平读者** (`SimulatedReader`) | 静态 `_READER_SYSTEM_PROMPT` + `frozen_env` + `learner_profile` + **去答案版** `candidate_chapter` + `hidden_transfer_task`；彻底屏蔽调研记录、剧本内部说明、草稿与答案解析 | `[]` | `InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware(3)`、`ToolErrorMiddleware` + `InMemorySaver` |
| **整章视觉与版式审阅** (`VisualLayoutCritic`) | 静态 `_VISUAL_SYSTEM_PROMPT` + `frozen_env` + `render_chapter` 截图路径与运行时报错 + 交互自检状态 + `_build_layout_summary` 章节结构摘要 | 可选 `inspect_image` | 常驻 4 件套 + `ModelCallLimitMiddleware(4)` + 按需 `InspectImageMiddleware` + `InMemorySaver` |

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_stage_review.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_review.py) 验证失败，再实现代码。
2. **Pytest（`tests/unit/authoring` 49/49 通过，含本 Task 新增 7 项）**：
   - 验证了 **Review Focus #3**：满 2 轮时若同时存在 `author` 跳步/迁移失败阻断项和 `simulator` 故障，坚决判定 `halt`（绝不降级放行）；
   - 验证了满 2 轮仅剩交互组件故障且迁移题通过时，正确替换成静态 `PitfallBox` 并写进 `warnings`，走 `degrade_and_publish`；
   - 验证了未满 2 轮时精准调用 `invalidate_from`（如打回 `interactive` 时保留 `sections/*.json`），以及模拟读者收到的上下文里绝对不包含答案、评分标准与调研历史；
   - 验证了渲染出错时的确定性阻断、单次同线程 JSON 纠偏重试及 `transfer_passed=False` 合成阻断逻辑。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **`transfer_passed=False` 的兜底合成阻断**：万一模拟读者模型把 `transfer_passed` 判了 `false` 却忘了写对应的 `author`/`architect`/`research` 级 `blocker`，代码会自动补一条针对 `author` 的合成阻断项，确保“没教会迁移任务”绝不会被放行发布。
- **多缺陷并存时的上游优先归因**：若一次盲审同时报出多个阶段的阻断项，按 `research > architect > author > interactive > editorial` 选择最上游的问题优先修复，避免下游在错误剧本上白做返工。
- **`SimulatedReader` 与 `VisualLayoutCritic` 允许分别指定不同模型**（`reader_model` 用强推理，`visual_model` 用强视觉多模态）。

---

## 4. 哪一个地方是你最应该关注的

1. **终审联调补强（已解决 `v2->v1` 渲染契约与本地看图问题）**：`_run_visual_critic` 在调用 `render_worker.render_chapter` 前会先通过 [compiler.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/compiler.py) 的 `compile_candidate_package` 把草稿编译为合法的 `chapter-package-v1`（避免真实 `ChapterRenderer` 报 `.chapter-error`），并自动点击“启动交互”再截全章长图；同时 `VisualLayoutCritic` 已接入 `InspectLocalRenderTool`（`inspect_render_image`）+ `LocalRenderImageMiddleware`，可直接安全查看本地 `renders/` 下的 PNG 截图。
2. **只改练习题（`target_id == "assessment"`）的缓存清理协同**：当阶段 5 打回 `author` 且只指明 `"assessment"` 时，阶段 5 调用 `invalidate_from("author", section_ids=set())`（保留全部小节与磁盘上的 `assessment_draft.json`），依赖 Task 5 在 `author.py` 中通过 `pending_repair["assessment"] = True` 强制重生成练习题。两者目前在单元测试中完全咬合。
