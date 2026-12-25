# Task 6 Review：阶段 3B — Playwright 渲染 Worker 与 `InteractiveSpecialist`

> 日期：2026-12-18 · 对应计划 Task 6（已完成并经两轮独立审校通过）

---

## 1. 这个 Task 做了什么

实现了编书 Workflow 的**阶段 3B（交互体验与视觉精工专岗）**以及共用的无头浏览器渲染底座 **`PlaywrightRenderWorker`**（供阶段 3B 组件自检与阶段 5 整章盲审共用），彻底解决**“互动无聊、场景交互简陋、前端代码破版报错”**的痛点。

它让交互开发彻底从主笔长文上下文中解耦出来：针对 `scenario` 编写结构化多步决策沙盘 DSL，针对 `simulator` 编写自适应亮/暗双色的自包含前端微应用，并在后台真机隔离环境下完成“渲染 → 亮暗截图 + 模拟点击控件 + 捕获控制台与遥测事件 → 不通过则在同线程自我返修（最多 2 轮）”的微循环。

---

## 2. 代码与架构全景

### 新增与修改文件
- [render_worker.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/render_worker.py)（新建）— `RenderResult`、`PlaywrightRenderWorker`、隔离测试沙箱 HTML 构造器与合成点击冒烟函数。
- [interactive.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/interactive.py)（新建）— 阶段 3B `InteractiveSpecialist` 节点与最多 2 轮自检返修微循环。
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/__init__.py)（修改）— 导出 `make_interactive_node`。
- [test_stage_interactive.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_interactive.py)（新建）— 11 项单元测试（涵盖沙箱隔离、脚本转义、UI bundle 遥测与 `.chapter-error` 捕获、2 轮自修与上限降级标注）。

### 功能链路

```text
LangGraph 进入 interactive_node(state, config)（与阶段 3A 并行）
   └─ 遍历 chapter_script.interactions 中的每个 InteractiveSpec：
         ├─ 若磁盘已有 interactive/{cid}.json 且非定向返修 → 直接复用（0 次模型/渲染调用）
         └─ 否则：
               ├─ InteractiveSpecialist:{cid} 生成 InteractiveArtifact JSON（带 schema 错 1 次重试）
               └─ 进入最多 3 次渲染检查（初始 1 次 + 最多 2 轮自修）：
                     ├─ PlaywrightRenderWorker.render_interactive(artifact, round_dir)
                     │     ├─ abort 所有外网请求，只本地 fulfill render.invalid
                     │     ├─ 捕获 console.error / pageerror / .chapter-error
                     │     ├─ 依次点击/输入交互控件，收集 window.__cfEvents 遥测
                     │     └─ 截取 light.png 与 dark.png（emulate_media + data-theme）
                     ├─ 全部通过 → verification_passed=True → 落盘返回
                     └─ 失败且轮次 < 2 → 同线程传回报错与截图路径（frozen_env=""）自修后再验；
                        满 2 轮仍失败 → 标注 verification_passed=False 与 issues 落盘（交阶段 5 兜底，不崩流）
```

### 每个文件实现了什么方法 / Model

1. **[render_worker.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/render_worker.py)**：
   - `RenderResult`（`dataclass`）：封装 `light_png`、`dark_png`、`console_errors`、`page_errors` 与 `interaction_events`。
   - `build_simulator_harness_html(artifact)`：用 `sandbox="allow-scripts"`（禁止 `allow-same-origin`）与 `connect-src 'none'` CSP 包裹 `simulator` 源码，提供 `--cf-bg`/`--cf-fg`/`--cf-accent` 亮暗主题变量及 `window.__cfEvents` 监听。
   - `build_scenario_harness_html(artifact)`：在未传入真实 `ui/` bundle 时提供轻量本地 `scenario` 渲染测试台（包含安全 `_safe_inline_json` 对 `</` 与行分隔符转义）。
   - `PlaywrightRenderWorker`：提供 `render_interactive(artifact, out_dir)` 与供阶段 5 使用的 `render_chapter(chapter_package, out_dir)`，支持异步卸载 `bundle.cjs` 子进程（`asyncio.to_thread`）、合成交互操作 `_smoke_interact_in_scope` 及 `.chapter-error` 捕获 `_collect_chapter_error`。

2. **[interactive.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/interactive.py)**：
   - `make_interactive_node(chat_model, render_worker, artifact_root, image_search_tool=None, inspect_tool=None)`：构造阶段 3B 节点。
   - `_resolve_repair_targets(...)`：按 `component_ids`/`target_id` 解析阶段 5 打回的定向修复组件。
   - `_parse_interactive_artifact(...)` & `_parse_with_schema_retry(...)`：强校验 `component_id`/`kind` 一致性及 `html`/`scenario_dsl` 互斥必填要求，失败同线程重试 1 次。
   - `_evaluate_render_result(...)` & `_build_self_repair_prompt(...)`：判定渲染是否零报错且成功触发过交互遥测事件，失败时拼装诊断反馈继续同线程修复。

### 该阶段 Agent 的上下文、工具与中间件
- **上下文**：静态 `_INTERACTIVE_SYSTEM_PROMPT` + 冻结的 `frozen_env` + 章节主案例/术语表 + 当前 `InteractiveSpec`（**屏蔽 `hidden_transfer_task`**）。同一组件的 schema 重试与最多 2 轮自修均在同 `InMemorySaver` 线程传 `frozen_env=""`，保护 KV Cache 前缀。
- **工具**：`[image_search, inspect_image]`（按传入可选注入）。
- **复用的中间件**（通过 `build_stage_agent`）：`InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware(6)`、`InspectImageMiddleware(inspect_tool)`（传入 `inspect_tool` 时开启）、`ToolErrorMiddleware` + `InMemorySaver`。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **两轮 TDD 与独立审校闭环**：第一轮实现后，独立审校发现 UI bundle 渲染路径漏检 `.chapter-error`、缺少 `window.__cfEvents` 初始化、内联 JSON 未转义 `</script>` 等 1 个 Important + 3 个 Minor 问题；随后全部补修并由审校复核通过。
2. **Pytest（`tests/unit/authoring` 37/37 通过，含本 Task 11 项）**：覆盖沙箱 iframe 隔离与 `</script>` 转义、UI bundle `scenario` 遥测与 `.chapter-error` 捕获、模拟器 2 轮内自修成功、满 2 轮耗尽安全落盘 `verification_passed=False`、缓存复用与单组件定向返修、`component_id`/`kind` 错配拦截。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **惰性导入 `playwright.async_api`**：与项目现有 `checks/book_eval/judge.py` 保持一致，当前 `.conda` 环境未全局预装 `playwright` 时不影响模块导入与纯单元测试，实机运行时（如挂载 `.chapterflow/eval_deps`）再触发浏览器启动。
- **对齐真实前端的渲染与本地看图补强（终审联调修复）**：`PlaywrightRenderWorker._build_scenario_chapter_package` 已升级为输出严格通过 `validate_chapter` 的 `chapter-package-v1`（使用原生 `ScenarioSandbox`），并与 `InteractiveDemo.tsx` 统一了 `img-src data:` CSP 与 `--cf-*` / `--bg-canvas` 双色主题变量；同时 `InteractiveSpecialist` 现额外装配了 `InspectLocalRenderTool`（`inspect_render_image`）+ `LocalRenderImageMiddleware`，可直接安全读取 `renders/` 目录下的本地 PNG 截图进行视觉自修。
- **自检失败不抛异常中断节点**：达到 2 轮上限后老实记录 `verification_passed=False` 与 `issues` 落盘并放行到统稿与阶段 5，由阶段 5 按“核心教学 vs 非关键交互”分层决策是暂停发布还是降级发布。

---

## 4. 哪一个地方是你最应该关注的

1. **运行环境中的 Playwright 依赖**：当前 `.conda\python.exe` 内默认没有 `playwright` 包（之前测评脚本是用 `$env:PYTHONPATH = ".chapterflow/eval_deps"` + 系统 Edge 运行的，见 `checks/eval_book_quality` 说明）。等到真正联调阶段 3B/5 实机截图时，需要决定是直接装进 `.conda` 还是在启动脚本配置 `PYTHONPATH`。
2. **跨阶段衔接提示（已在后续 Task 9/10 中处理）**：
   - `author_node` 与 `interactive_node` 并行运行时都返回 `pending_repair: None`，Task 9 需要在 `AuthoringState` 上配好幂等 reducer 避免 LangGraph 并发键写冲突；
   - 现有 `InspectImageTool._arun`（[inspect_image.py#L115](file:///d:/Project/ChapterFlow/chapterflow/agent/tools/inspect_image.py#L115)）限制 `thread_id` 必须以 `livingbook:` 开头，未来若在实机编书阶段开启 `inspect_image` 看图，需要放宽该前缀校验以支持 `authoring:` 会话。
