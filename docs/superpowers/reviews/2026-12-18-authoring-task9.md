# Task 9 Review：外层 LangGraph `StateGraph` 总编排、断点续跑与 Prompt Cache 回归

> 日期：2026-12-18 · 对应计划 Task 9（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

把 Task 1–8 拆好的五大独立阶段和双路门禁，正式焊成一整张可持久化、可并发分支、可中途取消并从断点恢复的 **LangGraph `StateGraph` 制书流水线 `AuthoringWorkflow`**，并把产出的 `chapter-package-v2` 章节编译进现有正式书库 `LibraryStore`。

它是整个后台“闷头精编 2～5 分钟”的执行心脏：在入口冻结时间/环境快照保证 Prompt Caching 前缀不漂移；中途哪怕在小节 2/4 写一半时被取消或断开，调用 `resume_chapter` 也能直接从第 2 节续跑，既不重跑前面已完成的调研、剧本和第 1 节，也保持与中断前完全逐字节一致的请求前缀。

---

## 2. 代码与架构全景

### 新增与修改文件
- [models.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py)（修改）— 为 `AuthoringState["pending_repair"]` 与 `AuthoringState["current_stage"]` 增加幂等 `_replace_value` reducer。
- [workflow.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/workflow.py)（新建）— `AuthoringWorkflow`、`AuthoringOutcome`、`compile_candidate_package` 与 `publish` / `halt` 终端节点。
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/__init__.py)（修改）— 导出 `AuthoringOutcome` 与 `AuthoringWorkflow`。
- [test_authoring_workflow.py](file:///d:/Project/ChapterFlow/tests/integration/test_authoring_workflow.py)（新建）— 6 项端到端集成测试（接入真实 `AsyncSqliteSaver` 与 `LibraryStore`）。

### 功能链路（LangGraph 状态机拓扑）

```text
START ──▶ research ──▶ architect ──┬──▶ author (3A 串行小节) ─────────┐
                                   └──▶ interactive (3B 交互+渲染) ───┴──▶ editorial ──▶ review
                                                                                            │
   ┌────── research / architect / author / interactive / editorial (<=2 轮定向返修) ────────┤
   │                                                                                        │
   ├────── "publish" (含 degrade_and_publish) ──▶ compile_candidate_package ──▶ LibraryStore.save_book ──▶ END
   └────── "halt" (超限阻断) ──────────────────▶ 输出停发诊断结果 (不写正式库) ─────────────────────────▶ END
```

### 每个文件实现了什么方法 / Model
- **[models.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py)**：新增 `_replace_value(_old, new)` reducer，解决阶段 3A 与 3B 并行结束时同时返回 `pending_repair: None` 触发 LangGraph `InvalidUpdateError` 的问题。
- **[workflow.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/workflow.py)**：
  - `AuthoringOutcome`（`dataclass`）：承载 `status`（`"published" | "degraded" | "halted"`）、`book_id`、`chapter_key`、`candidate_chapter`、`review_report`、`saved_catalog`、`warnings`、`revision_round`。
  - `_FrozenEnvDoc`（内部 Pydantic Model）：把入口冻结的 `turn_started_at` 存入 `frozen_env.json`。
  - `compile_candidate_package(candidate_chapter, chapter_script=None, blueprint=None)`：确定性编译器，把阶段 4 的块结构（`RichText`、`CodeBlock`、`ComparisonTable`、`PitfallBox`、`CollapsibleNote`、`ImageBlock`、`InteractiveSimulator`、`InteractiveScenario`、`takeaway_checklist`、`assessment`）转为通过 `validate_chapter` 校验的正式书包结构。
  - `AuthoringWorkflow`：
    - `_build_graph()`：构建并编译 8 节点 `StateGraph(AuthoringState)`。
    - `run_chapter(book_id, chapter_key, blueprint, ...)`：检查未完成断点、冻结 `turn_started_at`、以 `thread_id="authoring:{book_id}:{chapter_key}"` 启动图执行。
    - `resume_chapter(book_id, chapter_key, ...)`：传入 `None` 从最近已落盘的节点/小节断点无缝续跑。
    - `_publish_node` & `_halt_node`：发布节点先从 `LibraryStore` 读取已有章节保留其内容与版本，再追加/更新当前章并事务提交；停发节点保留现场诊断而不污染正式库。

> 说明：本层作为纯确定性编排与发布桥接器，不单独新增 LLM Agent、工具或中间件，而是把 Task 3～8 的所有节点直接接入同一条持久化状态机。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_authoring_workflow.py](file:///d:/Project/ChapterFlow/tests/integration/test_authoring_workflow.py) 验证报错，再实现代码。
2. **集成测试（接入真实 `AsyncSqliteSaver` 与真实 `LibraryStore`，非 Mock，6/6 通过，累计 55/55 通过）**：
   - 验证了 **Review Focus #2**：在阶段 3A 写到第 2 节时触发真实 `asyncio.Task.cancel()`，随后调用 `resume_chapter`：阶段 1、阶段 2、第 1 节均**只执行 1 次**不重跑；第 2 节恢复时收到的 `[SystemMessage, HumanMessage]`（含 `<env turn_started_at="..."/>`）与中断前**逐字节一致**；最终顺利发布入库；
   - 验证了阶段 5 → `interactive` → `editorial` → `review` → `publish` 返修闭环；
   - 验证了超限 `halt` 不入库、超限 `degrade_and_publish` 降级入库，以及多章续写时前序章节 ID 与版本号完整保留。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **v2 块到正式库契约的独立编译模块（[compiler.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/compiler.py)）**：`compile_candidate_package` 已抽离至独立模块 `compiler.py`（`workflow.py` 保留重导出），供阶段 5 真机渲染预览与最终 `LibraryStore.save_book` 共用，彻底消除循环依赖并确保 `ScenarioSandbox` 与 `InteractiveDemo` 均可一次通过 `validate_chapter`。
- **未完成断点拒绝覆盖**：如果某一章已有未完成的断点（`existing.next` 非空），再次调 `run_chapter` 会直接报错拦截，要求走 `resume_chapter`，防止意外重开覆盖用户已消耗的精编进度。

---

## 4. 哪一个地方是你最应该关注的

1. **LangGraph `AsyncSqliteSaver` 的 msgpack 类型白名单告警**：运行集成测试时，LangGraph 1.x 会对序列化在 `AuthoringState` 里的 `chapterflow.authoring.models` Pydantic 类发出反序列化未注册告警（提示可配置 `allowed_msgpack_modules` 或设 `LANGGRAPH_STRICT_MSGPACK=true`）。目前没动公共 `checkpoint.py`，Task 10 收尾或后续清理时建议把 `chapterflow.authoring.models` 加入 `JsonPlusSerializer` 白名单，避免未来升级 LangGraph 报错。
2. **已完成章节的再次重跑**：`run_chapter` 只拦截未完成断点（`existing.next`）；如果对已完成的同一 `(book_id, chapter_key)` 再次调 `run_chapter` 且未先调 `ArtifactStore.invalidate_from("research")`，阶段节点会直接复用磁盘旧产物。后续接入 CLI/HTTP 重编入口时记得显式清理对应 `ArtifactStore`。
