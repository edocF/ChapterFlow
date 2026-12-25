# Task 5 Review：阶段 3A — 按小节串行深写 `LeadAuthor` 节点

> 日期：2026-12-18 · 对应计划 Task 5（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

实现了编书 Workflow 的**阶段 3A（主笔按小节串行深写 + 章末收口练习）**节点，专门解决此前的两大痛点：**“长度深度不够”**和**“前后小节逻辑脱节 / 教考分离”**。

与传统一次性整章生成不同，`LeadAuthor` 会严格按剧本 `s1 -> s2 -> ... -> sN` **逐节单独发起专注写作**，每写完一节立刻原子落盘，再把本节推进后的核心摘要传递给下一节；同时绝不让主笔分散精力去写 HTML/JS 交互代码（只按约定插入 `{{interaction:<component_id>}}` 锚点）。全部小节写完后，由**同一位主笔**补写紧扣主线的章末练习题（且严格屏蔽隐藏迁移验收题，防止泄露考题）。

---

## 2. 代码与架构全景

### 新增与修改文件
- [author.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/author.py)（新建）— 阶段 3A 按节串行主笔、章末收口练习及定向单节返修实现。
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/__init__.py)（修改）— 导出 `make_author_node`。
- [test_stage_author.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_author.py)（新建）— 7 项单元测试（覆盖串行串联、隐藏题隔离、中途断点续写、单节定向返修与格式自愈）。

### 功能链路

```text
LangGraph 进入 author_node(state, config)
   ├─ 解析 pending_repair → 判定是否针对 "author"，提取 repair_section_ids 与 repair_assessment
   ├─ 按剧本顺序循环每一节 (s1 -> s2 -> ... -> sN)：
   │     ├─ 若磁盘已有 sections/{sid}.json 且不在 repair_section_ids 中 → 直接复用（0 次模型调用）
   │     └─ 否则构造聚焦上下文（主案例 + 术语表 + 前置 prior_summaries + 本节资料 + 交互锚点）
   │           └─ LeadAuthor:{sid} Agent 生成 SectionDraft JSON（格式报错同线程重试 1 次）
   │                 └─ 立即落盘 sections/{sid}.json（保证中途取消不丢失已完成小节）
   │                 └─ 追加 summary_for_next 喂给下一节
   ├─ 检查 assessment_draft.json：
   │     └─ 缺失或需要返修 → LeadAuthor:assessment 生成 2~3 道高迁移收口练习（不含 hidden_transfer_task）→ 落盘
   └─ 返回 {"section_drafts", "assessment", "pending_repair": None}（不覆写 current_stage，兼容与 3B 并行）
```

### 每个文件实现了什么方法 / Model
- **新增内部 Model**：`_AssessmentDraft(BaseModel)`（[author.py#L56-L62](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/author.py#L56-L62)），允许保留额外题目字段（`extra="allow"`）并要求非空 `questions` 列表，用于复用 `ArtifactStore.save_json` 原子存盘 `assessment_draft.json`。
- **主要函数**（[author.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/author.py)）：
  - `make_author_node(chat_model, artifact_root)`：构建阶段 3A 节点。
  - `_resolve_repair_targets(pending_repair, chapter_script)`：解析定向返修目标（支持按 `section_ids`、`target_id`、`assessment=True` 或整章重写）。
  - `_build_section_prompt(...)` & `_build_assessment_prompt(...)`：构造单节写作与收口出题的确定性输入（刻意排除 `hidden_transfer_task`）。
  - `_parse_section_draft(...)` & `_parse_assessment_draft(...)`：解析 JSON 并补全缺省的 `section_id`/`title`。

### 该阶段 Agent 的上下文、工具与中间件
- **上下文**：静态 `_LEAD_AUTHOR_SYSTEM_PROMPT` + 外层冻结 `frozen_env` + 剧本主案例/术语表 + 前序各节 `prior_summaries` + 调研简报 + 当前小节的 `InteractiveSpec` 占位契约。**完全隔离了 `hidden_transfer_task` 和前端代码上下文**；格式校验重试时在同一 `InMemorySaver` 线程传 `frozen_env=""` 保护前缀缓存。
- **工具**：`[]`（纯创作角色，所有资料已在阶段 1 整理进简报，不边写边搜）。
- **复用的中间件**（通过 `build_stage_agent`）：`InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware(3)`、`ToolErrorMiddleware` + `InMemorySaver`。

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_stage_author.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_author.py) 跑失败，再实现代码。
2. **Pytest（`tests/unit/authoring` 26/26 通过，含本 Task 新增 7 项）**：
   - 验证了第 2 节输入确实收到了第 1 节的 `summary_for_next` 与 `{{interaction:sim1}}` 契约，且提示词中**完全不包含** `hidden_transfer_task`；
   - 验证了中途断点续写：磁盘预存 `s1` 后重跑，直接跳过 `s1`（0 次调用），只补写 `s2`/`s3`/`assessment`；
   - 验证了单节定向返修：`pending_repair` 指定 `section_ids=["s2"]` 时**全局仅调用 1 次模型重修 `s2`**，`s1`/`s3`/`assessment` 原封不动；同时验证了 `s2` 二次校验失败时不会污染已保存的 `s1`。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **不改写 `current_stage` 字段**：阶段 3A 返回值刻意不写 `current_stage`，避免 Task 9 在 LangGraph 中让阶段 3A 与阶段 3B 并行汇聚到阶段 4 时发生状态键并发写冲突。
- **每写完一节立刻写盘，而不是整阶段写完统一落盘**：把中断恢复粒度细化到“小节级”，配合前面 Task 1 的 `ArtifactStore`，后面第 3 节挂了重试时前两节 0 浪费。

---

## 4. 哪一个地方是你最应该关注的

1. **[author.py#L294-L388](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/author.py#L294-L388) 的单节上下文组装**：目前 `ResearchBrief` 是整份放进单节 `payload` 里的（[author.py#L165-L172](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/author.py#L165-L172)）。正常一章的简报大约几千字完全够用；如果未来某章调研简报特别庞大，可以在 `SectionSpec` 加引用标签只切本节相关的 `findings`。
2. **[author.py#L129-L139](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/author.py#L129-L139) 的 `_parse_section_draft`**：目前在 `section_id` 缺失或为空时会自动补全为当前 `section.section_id`；如果模型返回了非空但拼错的 `section_id`，仍会按当前 `sections/{section.section_id}.json` 保存，建议后续若需更严格可改为直接校验匹配。
