# Task 1 Review：中间契约模型与阶段级产物存储

> 日期：2026-12-18 · 对应计划 Task 1（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

为新的“五段式闭环制书 Workflow”搭建了**所有阶段之间交接的数据契约（Pydantic v2 模型 + LangGraph 状态字典）**，以及**支持原子写入和局部失效重算的磁盘产物持久化层 `ArtifactStore`**。

它解决的核心问题：
- 以前单 Agent 把所有信息混在对话消息里，导致跨阶段交接失真、断电重跑要从头再来；
- 现在每个阶段都通过强类型 JSON 文件交接（剧本、调研简报、单节草稿、交互产物、盲审报告），并且当阶段 5 仅打回“第 2 节”或“某个交互组件”时，可以只精准清理受影响的产物而不删掉已完成的其它小节。

---

## 2. 代码与架构全景

### 新增代码文件
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/__init__.py) — `chapterflow.authoring` 包初始化入口（后续 Task 9/10 会补充 `AuthoringWorkflow`、`CourseLeadAgent` 导出）。
- [models.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py) — 全部 11 个 Pydantic v2 契约模型及 LangGraph 的 `AuthoringState`。
- [artifacts.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/artifacts.py) — `ArtifactStore` 磁盘产物管理器。
- [test_models_and_artifacts.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_models_and_artifacts.py) — 5 项单元测试。

### 功能链路

```text
Workflow 各阶段产出 Pydantic 模型
   │
   ▼
ArtifactStore.save_json("sections/s2.json", draft)
   ├─ 1. _validate_segment / _resolve_path（拦截路径穿越、Windows 保留设备名、软链接/目录联接）
   ├─ 2. mkstemp(.save-*.tmp) + flush + fsync（同目录临时文件落盘）
   └─ 3. os.replace（原子替换目标文件，防止中断写出半截 JSON）

当阶段 5 触发定向返修或断点失效时：
ArtifactStore.invalidate_from("author", section_ids={"s2"})
   ├─ 仅删除 sections/s2.json
   ├─ 保留 sections/s1.json、sections/s3.json、interactive/*.json、research_brief.json
   └─ 级联清理下游 candidate_chapter.json 与 review_report.json
```

### 每个文件实现了什么方法 / 类

1. **[models.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py)** 定义了 11 个 Pydantic Model 和 1 个 TypedDict：
   - `BlueprintChapter`：全书路线中的单章节点（`chapter_key`、`title`、`intent`、`status`、`focus`、`prerequisites`）。
   - `BookBlueprint`：阶段 0 与用户共创确认的全书骨架（总目标、读者起点画像 `learner_profile`、章节列表、学习者状态摘要）。
   - `ResearchFinding` & `ResearchBrief`：阶段 1 的单条核验发现与 4 路调研汇总简报（含 `analogies`、`case_studies`、`misconceptions`、`evidence_gaps`）。
   - `SectionSpec`：阶段 2 剧本中单个小节的认知阶梯契约（`entry_state` → `conflict` → `target_leap` → `hook` + `key_takeaway_anchors`）。
   - `InteractiveSpec`：交互埋点契约，限定 `kind` 为 `"simulator" | "scenario"`、`placement` 为 `"before_explain" | "after_explain"`，定义初始状态、控件、预期顿悟与需上报的遥测字段。
   - `ChapterScript`：阶段 2 输出的完整章节剧本，内置硬校验：`sections` 必须在 `3..5` 节之间、`interactions` 最多 `2` 个，并通过 `@model_validator` `_validate_interaction_section_refs()` 校验每个交互挂靠的 `section_id` 必须真实存在于 `sections` 中。
   - `SectionDraft`：阶段 3A 按节串行写作的单节草稿，包含 `markdown`、`summary_for_next`（给下一节的推进摘要）与 `interaction_anchors`。
   - `InteractiveArtifact`：阶段 3B 的产出，承载 `simulator` 的 `html` 或 `scenario` 的 `scenario_dsl`、`telemetry_schema`、`verification_passed` 及自检问题列表。
   - `ReviewFinding` & `ReviewReport`：阶段 5 **双路**盲审报告（`critic` 严格限定为 `"reader" | "visual"`，不包含事实核查员）。
   - `AuthoringState(TypedDict, total=False)`：贯穿 LangGraph 整章编排图的共享状态结构（含用于 Prompt Cache 前缀冻结的 `frozen_env`）。

2. **[artifacts.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/artifacts.py)** 实现了：
   - `_is_linked(path)` / `_validate_segment(segment, label)`：路径安全校验（防 `..`、反斜杠、盘符冒号、空字节、Windows 保留名 `CON`/`NUL`/`COM1` 等及 symlink/junction）。
   - `ArtifactStore.__init__(root, book_id, chapter_key)`：锁定产物根目录 `<root>/books/<book_id>/authoring/<chapter_key>`。
   - `ArtifactStore._resolve_path(name)`：逐级检查路径成分与联接，确保绝不逃逸出章节目录。
   - `ArtifactStore.save_json(name, model)`：同目录临时文件 + `fsync` + `os.replace` 原子写入。
   - `ArtifactStore.load_json(name, cls)`：存在则用 `cls.model_validate_json` 反序列化，不存在返回 `None`。
   - `ArtifactStore.invalidate_from(stage, section_ids=None, component_ids=None)`：按 `research -> architect -> author -> interactive -> editorial -> review` 顺序做全量级联清理，或在指定 `section_ids` / `component_ids` 时仅精准失效对应文件及下游合龙/审校产物。

> 注：本 Task 为纯数据结构与磁盘存储层，尚未涉及 Agent 实例、工具或中间件（将在 Task 2 起引入 `create_agent` 与 `chapterflow/agent/middleware/`）。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写出 [test_models_and_artifacts.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_models_and_artifacts.py) 的 5 个测试运行确认因模块未创建而失败，再实现代码。
2. **Pytest**：`.\.conda\python.exe -m pytest tests/unit/authoring/test_models_and_artifacts.py -v` → **5/5 通过**，覆盖模型边界校验（节数越界、交互超限、悬空 `section_id`、双路 `critic` 约束）、原子读写、路径穿越拦截、定向与级联失效。
3. **静态检查与类型检查**：
   - `ruff check chapterflow/authoring tests/unit/authoring/test_models_and_artifacts.py` → **0 错误**；
   - `pyright chapterflow/authoring` → **0 错误、0 警告**。

### 替你做的工程决策
- **产物存储目录位置**：把阶段中间产物放在 `<storage_root>/books/<book_id>/authoring/<chapter_key>/` 下（与现有 `.chapterflow/books/<book_id>/` 结构自然对齐，且便于按章清理或断点检查），而不是混入 `work/`。
- **阶段 3A 与 3B 的并行失效隔离**：在 `invalidate_from` 中，按 `STAGE_ORDER` 处理完整级联时，如果从 `"author"` 定向传了 `section_ids`（只重修第 2 节），**刻意不清理同级的 `interactive/*.json`**，因为阶段 3A 和 3B 是并行双轨，重修文字小节不应浪费已经通过渲染自检的交互组件。

---

## 4. 哪一个地方是你最应该关注的

1. **[models.py#L80-L105](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py#L80-L105) 的 `ChapterScript` 硬约束**：这里写死了 `sections` 长度 `3..5`、`interactions` 上限 `2` 以及 `section_id` 引用校验。虽然符合我们设计文档里的默认建议，但如果你以后想允许短章（2 节）或长章（6 节），需要同步放宽这里的 `Field(min_length=3, max_length=5)`。
2. **[artifacts.py#L146-L160](file:///d:/Project/ChapterFlow/chapterflow/authoring/artifacts.py#L146-L160) 的定向失效规则**：当 `stage="author"` 且传入 `section_ids` 时，注意它不会删除 `assessment_draft.json`（只删对应 `sections/{id}.json` + 下游 `candidate_chapter.json` / `review_report.json`）。后续 Task 5 如果要单独返修章末练习题，需要通过全量 `stage="author"` 或在 Task 5 中显式重生成 `assessment_draft.json`。
