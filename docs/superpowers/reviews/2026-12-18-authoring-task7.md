# Task 7 Review：阶段 4 — 要点提炼与版式统稿 `EditorialLayout` 节点

> 日期：2026-12-18 · 对应计划 Task 7（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

实现了编书 Workflow 的**阶段 4（要点提炼、双轨合龙与版式统稿）**节点，直接解决你最不满意的痛点之一：**“要点不够突出”**，同时把阶段 3A 写的各节文字和阶段 3B 做的交互组件严丝合缝地拼成一整章 `candidate_chapter`。

它在不动核心技术事实和主案例的前提下，强行把平铺直叙的草稿重塑为扫描友好（scannable）的精品教材结构：**每节开头立“核心问题引导”和“一句话心智模型”，正文中穿插对比表、`PitfallBox` 警示框和可折叠高阶补充，章末提炼可带走的判断清单 `takeaway_checklist`**。并且通过代码级确定性校验，兜底防止模型在合龙时不小心漏掉任何交互组件。

---

## 2. 代码与架构全景

### 新增与修改文件
- [editorial.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/editorial.py)（新建）— 阶段 4 统稿 Agent、缓存复用、确定性交互组件补全与附件挂载逻辑。
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/__init__.py)（修改）— 导出 `make_editorial_node`。
- [test_stage_editorial.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_editorial.py)（新建）— 5 项单元测试。

### 功能链路

```text
阶段 3A (section_drafts + assessment) ──┐
                                        ├──▶ editorial_node(state, config)
阶段 3B (interactive_artifacts) ────────┘
   ├─ 若磁盘已有 candidate_chapter.json 且非定向返修 → 直接复用返回（0 次模型调用）
   └─ 否则加载并组装上下文（刻意屏蔽 hidden_transfer_task）
         ├─ EditorialLayout Agent 合龙生成 schema_version="chapter-package-v2" JSON
         │     （校验失败同线程重试 1 次，frozen_env=""）
         └─ _finalize_candidate_chapter 确定性收尾：
               ├─ 漏引用的交互组件 → 按 ChapterScript 的 section_id 与 placement 自动插入
               ├─ 把阶段 3B 验证过的 html / scenario_dsl / telemetry_schema / image_urls 精确挂回块属性
               ├─ 挂上阶段 3A 的 assessment 练习
               └─ 原子写入 candidate_chapter.json → 流转至 "review" 阶段
```

### 每个文件实现了什么方法 / Model
- **新增内部校验 Model**（[editorial.py#L66-L91](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/editorial.py#L66-L91)，均设 `extra="allow"`）：
  - `_BlockDoc`：校验每个内容块必须含非空 `type`。
  - `_SectionDoc`：校验每节必须含 `section_id` 和 `blocks`。
  - `_CandidateChapterDoc`：校验整章必须含 `schema_version`、`title`、非空 `sections` 与 `takeaway_checklist`，并用作 `ArtifactStore.save_json` 的持久化结构。
  - `_JsonDictDoc`：用于从磁盘读取 `assessment_draft.json`。
- **主要函数**（[editorial.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/editorial.py)）：
  - `make_editorial_node(chat_model, artifact_root)`：构造阶段 4 节点。
  - `_load_section_drafts` / `_load_interactive_artifacts` / `_load_assessment`：优先读内存 `state`，缺失时自动回退到 `ArtifactStore` 磁盘文件。
  - `_build_editorial_prompt(...)`：拼装待合龙草稿、交互元数据与练习（**显式排除 `hidden_transfer_task`**），支持 `"editorial"` 定向排版返修。
  - `_finalize_candidate_chapter(...)`：确定性补齐缺失的 `InteractiveSimulator` / `InteractiveScenario` 块，并把阶段 3B 的已验证产物字段原样挂回。

### 该阶段 Agent 的上下文、工具与中间件
- **上下文**：静态 `_EDITORIAL_SYSTEM_PROMPT` + 外层冻结 `frozen_env` + 按顺序排列的 `section_drafts`、`interactive_artifacts` 摘要（不含庞大源码，仅传 ID/状态/schema，源代码最后由确定性代码挂载，省 Token 又防模型改坏前端源码）+ `assessment` + 返修反馈。**不含 `hidden_transfer_task`**。
- **工具**：`[]`（纯编辑统稿节点）。
- **复用的中间件**（通过 `build_stage_agent`）：`InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware(3)`、`ToolErrorMiddleware` + `InMemorySaver`。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_stage_editorial.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_editorial.py) 确认失败，再实现代码。
2. **Pytest（`tests/unit/authoring` 42/42 通过，含本 Task 新增 5 项）**：
   - 验证了多节草稿 + 双模态交互 + 练习合龙后正确保留 `lead_question`、`mental_model`、`PitfallBox`、`takeaway_checklist` 与挂载的 `html`/`scenario_dsl`；
   - 验证了即使模型在 JSON 中忘记写入某交互组件，`_finalize_candidate_chapter` 也会按 `before_explain`/`after_explain` 自动插回正确位置；
   - 验证了同线程格式自愈重试（`frozen_env=""` 保护前缀）、二次仍错不写盘，以及从 `ArtifactStore` 缓存复用（0 次模型调用）。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **交互源码不喂给统稿模型（只传元数据，代码确定性挂载）**：如果把几百行 HTML/CSS/JS 或大段 DSL 传进统稿 Agent 再吐一遍，既烧 Token 又极易把刚才通过 Playwright 验证的交互代码改出 Bug。统稿 Agent 只需决定交互块摆在哪个过渡段落之间，最终源码由 `_finalize_candidate_chapter` 确定性挂上去。
- **支持从磁盘回退加载双轨产物**：无论 Task 9 总图是从 `state` 直接传下来，还是断点恢复时从磁盘加载，阶段 4 都能正常取齐 `sections/`、`interactive/` 和 `assessment_draft.json`。

---

## 4. 哪一个地方是你最应该关注的

1. **[_finalize_candidate_chapter#L332-L333](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/editorial.py#L332-L333) 对 `assessment` 的挂载逻辑**：目前仅在模型输出缺少 `assessment` 或为 `None` 时才回填阶段 3A 的 `assessment_draft.json`。因为我们要求“正文+练习必须同源”，如果未来担心统稿模型顺手篡改了练习题内容，可以把这里改成**无条件用阶段 3A 的权威 `assessment` 覆盖**。
2. **统一块类型约定（`RichText`, `CodeBlock`, `ComparisonTable`, `PitfallBox`, `InteractiveSimulator`, `InteractiveScenario`, `ImageBlock`, `CollapsibleNote`）**：Task 10 对接前端 `ChapterRenderer` 契约时，需要确保这里生成的 `chapter-package-v2` 块结构能无缝映射到 `ui/src/chapter/registry.tsx` 的渲染组件。
