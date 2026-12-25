# Task 4 Review：阶段 2 — 章节教学剧本 `PedagogicalArchitect` 节点

> 日期：2026-12-18 · 对应计划 Task 4（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

实现了编书 Workflow 的**阶段 2（章节教学剧本设计）**节点，在“查完资料”与“正式写字/做交互”之间强行插入一道**只做教学结构设计、绝不写正文**的规划门。

它产出的 `ChapterScript` 是一整章的“唯一教学契约”：确定 3～5 个由浅入深的认知小节阶梯、定死贯穿全章的唯一主案例与术语表、按知识类型自动把互动选型为 `simulator`（原理模拟器）或 `scenario`（情境决策沙盘），并把一道正文不剧透的“隐藏迁移验收题”埋进剧本供阶段 5 盲测使用。

---

## 2. 代码与架构全景

### 新增与修改文件
- [architect.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/architect.py)（新建）— 阶段 2 `PedagogicalArchitect` 节点及提示词、校验重试与返修补丁逻辑。
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/__init__.py)（修改）— 导出 `make_architect_node`。
- [test_stage_architect.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_architect.py)（新建）— 4 项单元测试。

### 功能链路

```text
LangGraph 进入 architect_node(state, config)
   ├─ 若 ArtifactStore 已有 chapter_script.json 且非返修 → 直接复用返回（0 次模型调用）
   ├─ 否则组装确定性上下文（book_goal + learner_profile + chapter + feedback_summary + research_brief）
   │     └─ 若为阶段 5 打回的剧本返修 → 额外附上 prior_script（磁盘或 state 兜底）与 repair_feedback
   ▼
PedagogicalArchitect Agent (build_stage_agent + InMemorySaver)
   ├─ 第 1 次生成 ChapterScript JSON（禁止写正文）
   ├─ Pydantic 强校验（3..5 节、<=2 交互、section_id 引用有效）
   │     └─ 若校验失败 → 同线程附加精确 ValidationError 重试 1 次（frozen_env="" 不破坏前缀）
   └─ 校验通过 → ArtifactStore.save_json("chapter_script.json", script) → 流转到 "produce" 阶段
```

### 每个文件实现了什么方法 / Model
- **复用的 Model**（来自 [models.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py)）：`ChapterScript`、`SectionSpec`、`InteractiveSpec`、`ResearchBrief`、`BookBlueprint`、`BlueprintChapter`、`AuthoringState`。
- **[architect.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/architect.py) 主要函数**：
  - `make_architect_node(chat_model, artifact_root)`：构造返回异步节点 `architect_node(state, config)`。
  - `_build_architect_prompt(...)`：生成新编或局部补丁剧本的确定性 JSON 输入。
  - `_coerce_model[T: BaseModel](raw, cls)`：统一将 dict 或 Pydantic 实例还原为目标模型。
  - `_is_architect_repair(pending_repair)`：判断返修是否指向 `"architect"`。
  - `_strip_markdown_fences(raw)` / `_subthread_id(base, suffix)`：清理解析围栏与截断过长会话 ID。

### 该阶段 Agent 的上下文、工具与中间件
- **上下文**：静态系统提示词 `_ARCHITECT_SYSTEM_PROMPT`（严禁写正文、强制 3～5 节认知阶梯、统一 `running_example`/`glossary`、`simulator`/`scenario` 自动选型规则、隐藏迁移题规范），配合外层冻结的 `frozen_env` 与调研简报 `ResearchBrief`；同线程重试时传 `frozen_env=""` 复用 KV Cache。
- **工具**：`[]`（纯架构设计节点，不直接搜索或写盘，彻底避免工具噪音）。
- **复用的中间件**（通过 `build_stage_agent`）：`InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware(3)`、`ToolErrorMiddleware` + LangGraph `InMemorySaver`。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_stage_architect.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_architect.py) 验证报错，再写实现。
2. **Pytest（`tests/unit/authoring` 19/19 通过）**：
   - 验证了完整产出 3～5 节剧本、同时包含 `simulator` 与 `scenario` 两种自动选型交互并持久化；
   - 验证了首次输出仅 1 节触发 `ValidationError` 后，同线程附带错误信息且 `frozen_env=""` 重试成功（以及二次仍失败时不写脏文件直接报错）；
   - 验证了缓存命中（0 次调用）及 `"architect"` 返修时带 `existing_script` 打补丁重存。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **返修时保留 `state["chapter_script"]` 兜底（[architect.py#L225-L227](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/architect.py#L225-L227)）**：因为一旦阶段 5 调用 `ArtifactStore.invalidate_from("architect")` 清除了磁盘上的 `chapter_script.json`，节点仍可从内存 `state` 取回旧剧本让模型局部打补丁，而不必盲写一份全新剧本。
- **保持 0～2 个交互的 Schema 宽容度**：Schema 允许 `0..2` 个交互（兼容极端纯概念或测试夹具），在 `_ARCHITECT_SYSTEM_PROMPT` 中强引导每章规划 1～2 个交互。

---

## 4. 哪一个地方是你最应该关注的

1. **[_ARCHITECT_SYSTEM_PROMPT](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/architect.py#L31-L82)**：这是决定整本书**“像不像人类教程、互动有没有意思”**的源头提示词。后续真实模型跑出来如果发现拆节太碎、或者交互偏向选择题思维，优先调整的就是这里对 `conflict`/`target_leap` 和 `simulator`/`scenario` 的选型标准。
2. **[architect.py#L218-L223](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/architect.py#L218-L223) 的缓存命中返回值**：与阶段 1 一样，命中缓存时会返回 `pending_repair: None`，Task 9 总图编排时需确保定向返修直接跳转到目标阶段，不要让下游返修途经上游缓存节点。
