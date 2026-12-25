# Task 3 Review：阶段 1 — 四路并行调研与 `ResearchBrief` 教学化整编

> 日期：2026-12-18 · 对应计划 Task 3（已完成并经独立审校通过）

---

## 1. 这个 Task 做了什么

实现了编书 Workflow 的**阶段 1（广泛资料搜索与教学化整编）**节点，彻底解决此前“凭记忆浅写、缺少经典讲法、真实案例与误区反例”的问题。

它由**4 路独立并行调研员 Agent** 分别搜集四个教学维度的资料，再交由**整编者 Agent**汇总成按教学维度分类的 `ResearchBrief` 并落盘缓存。即使某一路搜索超时或报错，其余三路依然正常成稿，且缺口会被显式写进 `evidence_gaps`，绝不强行编造来源或拖垮整章生成。

---

## 2. 代码与架构全景

### 新增与修改文件
- [__init__.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/__init__.py) — 导出 `RESEARCH_TRACKS` 与 `make_research_node`。
- [research.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/research.py) — 阶段 1 LangGraph 节点、4 路并行调研、超时容错、JSON 整编重试、缓存复用与补搜合并逻辑。
- [test_stage_research.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_research.py) — 单元测试（含 Review Focus #1 部分失败容错测试及超长网页落盘 `read_file` 沙箱回读测试）。

### 功能链路

```text
LangGraph 进入 research_node(state, config)
   ├─ 若 ArtifactStore 已有 research_brief.json 且非返修补搜 → 直接复用缓存返回（0 次模型调用）
   ├─ 若为常规新编：
   │     ├─ asyncio.gather 并行启动 4 个 Track Agent（每路带 asyncio.timeout）：
   │     │     ① primary_docs（权威一手文档/最新规范）
   │     │     ② pedagogy（优秀教程讲法/心智模型/类比）
   │     │     ③ real_cases（真实工程/生活案例与数据）
   │     │     ④ misconceptions（新手常见误区/混淆点/反例）
   │     ├─ 失败/超时/空输出路线 → 记录到 partial_gaps（不抛异常、不中断其余路线）
   │     └─ 汇总 4 路结果 → ResearchSynthesizer Agent 输出 ResearchBrief JSON（校验失败最多同线程重试 1 次）
   │           └─ _preserve_partial_gaps 兜底保留未成功路线的缺口说明 → 落盘 research_brief.json
   └─ 若阶段 5 定向打回补搜（pending_repair）：
         └─ SupplementalResearcher Agent 定向补搜 → 整编增量 → _merge_research_briefs 去重合并进原简报
```

### 每个文件实现了什么方法 / Model
- **复用的 Model**（来自 [models.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/models.py)）：`AuthoringState`、`BookBlueprint`、`BlueprintChapter`、`ResearchBrief`、`ResearchFinding`。
- **[research.py](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/research.py) 主要函数**：
  - `make_research_node(...)`：工厂函数，返回异步 LangGraph 节点 `research_node(state, config)`。
  - `_chapter_context_payload(...)` / `_build_track_prompt(...)` / `_build_supplemental_prompt(...)` / `_build_synthesizer_prompt(...)`：确定性 JSON 序列化输入构造，严格保持 `RESEARCH_TRACKS` 顺序以稳定前缀。
  - `_synthesize_brief(...)`：调用 `ResearchSynthesizer` 生成并校验 `ResearchBrief`，遇 JSON/Schema 报错在同 `InMemorySaver` 线程用 `frozen_env=""` 重试一次。
  - `_preserve_partial_gaps(...)` & `_merge_research_briefs(...)`：保障失败路线的缺口不被整编模型漏掉，并在补搜时按 `(track, claim, url)` 去重合并旧简报。
  - `_is_research_repair(...)`：识别 `pending_repair` 是否指向阶段 1 补搜。

### 该阶段 Agent 的上下文、工具与中间件

| 角色 | 系统提示词与上下文 | 工具 | 复用的中间件（通过 `build_stage_agent`） |
| :--- | :--- | :--- | :--- |
| **4 路调研员** (`Researcher:primary_docs` 等) & **补搜员** (`SupplementalResearcher`) | 静态轨道专属 `system_prompt` + `frozen_env` + 章节目标/读者画像/反馈 JSON；**相互完全隔离上下文** | `web_search` + `web_fetch` + `read_file`（有沙箱时挂载 `ReadFileTool`） | 常驻：`InvalidToolCallMiddleware`、`ProgressMiddleware`、`ModelCallLimitMiddleware(8)`、`ToolErrorMiddleware`；有沙箱时额外挂：`SandboxMiddleware(use_sandbox=True)`、`WebResultMiddleware`、`InMemorySaver`（关闭 `ToolFoldingMiddleware` 以兼容超长网页原文回读） |
| **整编者** (`ResearchSynthesizer`) | 静态合成提示词 + `frozen_env` + 按固定顺序排列的 4 路输出与 `partial_gaps` | 无工具（纯结构化合成） | 常驻 4 件套 + `ModelCallLimitMiddleware(3)` + 进程内 `InMemorySaver`（仅用于单次 JSON 格式自愈重试） |

---

## 3. 我是怎么验证的 & 有哪些决策是替你做的

### 验证过程与结果
1. **TDD 先红后绿**：先写 [test_stage_research.py](file:///d:/Project/ChapterFlow/tests/unit/authoring/test_stage_research.py) 验证报错，再写实现。
2. **Pytest（`tests/unit/authoring` 全部 15/15 通过）**：
   - 验证了 **Review Focus #1**：`misconceptions` 轨道抛出 `TimeoutError`、且整编模型故意没写进 `evidence_gaps` 时，兜底逻辑仍强制把 `"misconceptions"` 缺口补回最终 `ResearchBrief`；
   - 验证了空输出/真实 `asyncio.timeout` 到期容错、磁盘缓存命中复用（0 次模型调用）、补搜增量合并保留旧发现、整编 JSON 报错自动重试一次、以及 `WebResultMiddleware`/`ToolFoldingMiddleware` 挂载路径。
3. **静态与类型检查**：`ruff check` 0 错误、`pyright chapterflow/authoring` 0 错误 0 警告。

### 替你做的工程决策
- **整编校验失败的同线程单次自愈**：如果 `ResearchSynthesizer` 第一次吐出的 JSON 缺字段或带格式错误，允许用 `InMemorySaver` 在同线程带 `frozen_env=""` 自动纠偏一次，避免因偶发格式抖动白白重搜 4 路网页。
- **补搜采用增量合并而非推倒重来**：阶段 5 要求回炉补搜时，保留先前已经核验过的 `findings` 与案例，只做去重增量合并，节省 Token 且不丢已验证资料。
- **超长网页落盘与 `read_file` 完整回读闭环**：当 `WebResultMiddleware` 将 >6,000 字符的 `web_fetch` 结果落盘到沙箱预览文件时，调研 Agent 需要调用 `read_file` 查看完整正文；为此给每路调研/补搜 Agent 显式挂载了 `ReadFileTool`、`use_sandbox=use_sandbox_mw`（注入 `SandboxMiddleware`）、`InMemorySaver()` 并关闭 `ToolFoldingMiddleware`（`use_tool_folding=False`），保证多步调研过程中回读路径通畅且前缀不意外折叠。
- **无沙箱模式下的轻量兼容**：当外部未传入 `SandboxManager`（例如纯离线测试）时自动关闭 `use_sandbox`/`use_web_results`，有沙箱时自动开启以把 >6,000 字符的抓取页面落盘。

---

## 4. 哪一个地方是你最应该关注的

1. **Prompt 之外的 `WebResultMiddleware` 沙箱依赖**：目前 [web_results.py](file:///d:/Project/ChapterFlow/chapterflow/agent/web_results.py) 在 `thread_id` 不以 `livingbook:` 开头时，遇到超长网页会走 `sandbox.prepare(...)`（OpenSandbox）落盘。等到 Task 9 接总图时，必须确保传给阶段 1 的 `sandbox` 已有真实网关，否则长网页抓回来会因沙箱未配置报错。
2. **`_preserve_partial_gaps` 的缺口防漏匹配（[research.py#L264-L272](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/research.py#L264-L272)）**：目前是用赛道英文名（如 `"misconceptions"`）做子串查重；另外在缓存命中分支（[research.py#L406-L411](file:///d:/Project/ChapterFlow/chapterflow/authoring/stages/research.py#L406-L411)）会清空 `pending_repair: None`，Task 9 组装 LangGraph 路由时要注意 `route_after_review` 直接跳转目标节点而不是从 `research` 顺延经过。
