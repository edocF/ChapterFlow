# Task 10：反馈影响下一章——详细执行方案

> **For agentic workers:** 使用 `superpowers:executing-plans` 按 10.1–10.7 顺序实施。每步先运行失败测试，再实现、验证；最后做一次独立审查。本文件是待 review 的方案，本轮不执行功能改造、不提交、不推送。

**Goal：** 用户阅读第一章、作答并反馈后，能明确要求 Livingbook 据此生成第二章；第二章确实回应观察到的问题，保存为同一本可用书；取消、断线和进程重启不会丢失记录或重复保存。

**Architecture：** 保留现有 Livingbook Agent、文件工具、OpenSandbox、Turn/SSE 和两份 SQLite。客户端从正式章节及学习事件构造本次请求的反馈附件，Agent 自主作出教学判断，生成结束沿用整书校验与事务保存。增加“下一章”的范围校验，保护已保存章节。

**Tech Stack：** 当前 Python / FastAPI / LangGraph / SQLite / OpenSandbox / React / TypeScript，不新增框架。

**Spec：** `docs/superpowers/specs/2026-12-01-livingbook-agent-design.md`、`2026-12-03-ask-user-tool-design.md`；成品评分沿用 `docs/research/2026-12-02-livingbook-agent-evaluation.md`。早期 PostgreSQL / DTO / 发布工具方案不作为本轮实现依据。

主设计里“ask_user 尚未实施”的旧描述已过期，本方案以当前代码和已实施的 ask_user 设计为准。

## 先看这次到底交付什么

完成后的实际使用过程：

1. 用户要求“先写第一章”，Agent 在一次生成中交付一份含第一章的可用书。
2. 用户阅读、作答、打开提示、提交难度和文字反馈。记录先进入现有本地队列，再确认写入 SQLite。
3. 章末显示“本次将参考的学习记录”。用户可以只查看，也可以点“整理本章反馈”或“结合反馈生成下一章”。
4. 整理反馈：Agent 看真实记录，解释自己的判断，可以更新 Note / 路线；本次没有生成章节的要求。
5. 生成下一章：Agent 说明准备怎样调整，保留已有章，新增一章。没有必须补齐的选择时直接写；确实缺少关键决策时才用 ask_user。
6. 整本书通过校验并保存后，新章进入目录，用户可以打开并作答。此时才算生成成功。

**两章闭环是验收范围，不是产品只能有两章。** 同一个“生成下一章”操作以后仍可复用；这次验收到第二章，不自动开始第三章。

```mermaid
flowchart LR
    A[用户作答与反馈] --> B[确认同步至 SQLite]
    B --> C[用户选择整理或生成]
    C --> D[固定版本的反馈附件]
    D --> E[Agent 判断并编辑书稿]
    E -->|整理反馈| N[解释判断并更新 Note 或路线]
    E -->|生成下一章| F[新增章节并完整校验与事务保存]
    F --> G[同一本书出现第二章]
```

## 当前已经有的，以及缺的部分

| 当前代码 | 已有能力 | Task 10 补什么 |
| --- | --- | --- |
| `livingbook/database.py` | 版本化章节、六类学习事件、事件去重、整书事务保存 | 按章/版本/记录上限读取一致的数据；提供反馈所需查询 |
| `use-book-workspace.ts`、`book-event-queue.ts` | 作答与反馈本地排队、确认同步、刷新恢复 | 明确等待同步成功后，才能把这些记录交给 Agent |
| `livingbook/service.py`、`api/book_routes.py` | 书本 HTTP、执行互斥、取消、改目标 | 反馈预览、生成请求与正式版本绑定 |
| `agent/loop.py`、`agent/context.py` | 用户消息、checkpoint、恢复和 ask_user | 一次明确请求可携带程序生成的附件；恢复沿用原附件 |
| `livingbook/completion.py` | 组装书稿、修复校验错误、保存后才完成 | 下一章操作必须保留已有章，只增加一个新章 |
| Livingbook 提示词与 Skill | 已有教学原则、自由 Note、路线索引 | 解释实际递送的反馈格式与使用边界 |

现在缺的是反馈到 Agent 的连接，以及下一章操作的明确约束。不是重新建设一套学习系统。

## Global Constraints：本轮固定边界

- 目标、路线、Note 和章节源文件继续写磁盘，正式书、章节版本与学习事件继续写 SQLite。
- 不新增能力项、证据实体、教学阶段 DTO、反馈消费表、发布回执表或执行调度器。
- 不新增 Agent 业务工具。Agent 继续用现有读写文件、命令、网页及 ask_user。
- 不把数据库挂入沙箱，不开放 SQLite 命令执行，也不增加 `records/`、`context/` 或 `published/`。
- 不恢复 book_context 自动加载。goal / roadmap / Note 仍由 Agent 按需读取。
- 提交答案、反馈、打开页面和刷新都不自动调用模型。用户点整理、生成或明确发送要求时才开始。
- 不强制用户完成全部练习、诊断或 chapter_completed 才能继续。
- 本轮只用当前 Livingbook Agent；新的独立陪读 Agent、搜索供应商、图片生成和大规模盲评不在本轮增加。
- XML + Markdown 继续结合使用；选择性使用 **MUST / ONLY**，不写死“难就补课、对就跳过”的教学规则。

## 三个容易混淆的问题，先定清楚

### 1. “下一章”与“一次生成交付可用 book”不冲突

第一次保存时：`work/book.json = {"chapters":["01"]}`，数据库中的书有第一章。

第二次生成时：保留 `01`，新增例如 `02`，索引变成 `{"chapters":["01","02"]}`。完成节点仍校验并保存整本书。第二次成功后，同一本书有两章；第一章不变则沿用原 chapter_id / version，第二章由代码分配正式身份。

路线可以规划更远；未创作的后续章不用提前放进 book.json。路线节点仍是 Note 的索引，不强制对应一章。

### 2. 反馈怎样让 Agent 看见

采用**显式请求的附件**：用户点按钮，程序读取本章确定版本的事件和题目，整理成有限长度的数据，再随这次请求交给模型。

附件包含题目、用户实际提交、程序判分、提示/重试情况、用户反馈及来源版本。它不是自动生成的“用户已掌握”结论，也不是另一份原始事件流水。

请求消息及附件一起进入原 checkpoint，便于重启继续和核对当时模型看到了什么。原始事件的唯一权威来源仍是 library.sqlite；书稿目录没有反馈文件。

之后一次生成中的多次推理沿用同一份附件；不在每次推理时重新查询数据库、重新追加消息。恢复也不偷偷补入后来提交的记录。

### 3. 谁决定怎样调整教材

程序负责事实：哪一章、哪个版本、哪道题、提交了什么、能否按正式答案判分。

Agent 负责判断：可能哪里没理解、是表达问题还是前置不足、需要对比示例还是继续推进。判断写入自由 Markdown Note，可以有不确定性；不建立能力分数模型。

例如：选错 await 题，并反馈“还是不明白等待时其他任务怎么运行”。程序提供这些事实；Agent 可以决定第二章先用双任务时间线解释调度，再引入并发。不能仅因 difficulty=too_hard 就认定用户能力不足。

后面几个名称只表示现有数据的定位：book_revision 是整本成品书的修订号；chapter_version 是单章版本；source_key 是章节源目录的稳定名字，如 01；event_id / seq 是原有事件身份与排序号。都不是新增学习实体。

## 10.1：把已保存的学习事件整理成可核对的反馈

**修改位置**

- 修改 `chapterflow/livingbook/database.py`：增加本章记录的有上限读取。
- 新增 `chapterflow/livingbook/feedback.py`：反馈视图与客观题核对；不调用模型，不写 Note。
- 新增 `tests/unit/livingbook/test_feedback.py`。

**确定的接口**

- `LibraryStore.read_chapter_events(book_id, chapter_id, version, *, after=0, through_seq=None, limit=200) -> dict`。
- `build_learning_feedback(store, book_id, chapter_id, version, *, through_seq=None) -> dict`。

第一次预览时，在同一 SQLite 读事务中取得正式章包、book_revision、这本书当前的最大事件序号 H 和第一页记录。返回 chapter / book_revision / through_seq / events / next_after / has_more；每页最多 200 条。随后固定 H 分页读取该章、该版本且 seq ≤ H 的记录。已入库事件不可修改，分页不会把后来插入的记录带入。H 是“这次最多读到哪条已确认记录”，不是 task_id 或模型生成的身份。

已有 list_learning_events 接口保持兼容，不靠它的第一页猜测记录已经读完。

**反馈视图保留这些字段**

- `chapter_id`、`chapter_version`、`chapter_title`、`through_seq`，以及第一页快照的 book_revision。
- `event_count`：该章该版本在范围内的实际记录总数。
- `observations`：按题目的实际提交整理的观察；保留 event_id / seq、interaction_id、attempt、题干、提交内容和程序核对结果。
- `feedback`：用户的难度、文字意见和对应记录序号。
- `coverage`：是否截断、未包含的题目或记录数量、文本截断标记。

不增加公开领域 DTO；返回普通字典。HTTP 只需要一个三字段的反馈引用输入，见 10.2。

**具体规则**

| 记录 | 怎么处理 |
| --- | --- |
| 选择题 | 按该正式版本的 correct_option_ids 核对集合；未知选项或错误类型标为 invalid，不算答错 |
| 排序题 | 与该版本 correct_item_ids 按顺序完全一致才算正确 |
| 配对题 | 键集合与题目左侧项一致，匹配关系与 correct_pairs 一致；沿用现有多对一语义 |
| 短答 | 显示原回答，结果为 ungraded；不根据前端 evaluation 字段或关键词自动判掌握 |
| 提示、重试、信心 | 作为行为或自述保留，不自动变成能力结论 |
| 章末难度 | too_easy / just_right / too_hard 是体验；旧数据中不认识的值标 unknown，并保留可读原值 |
| 无作答 | 明确“没有已提交答案”，不能当作全部做对或全部不会 |
| 旧版本记录 | 用其原版本题目和评分核对，绝不混入新版本统计 |
| 格式不合的既有 payload | 标 invalid 并计数；一条坏记录不能导致整个反馈页面打不开 |

前端的 `answer_evaluated` 本来就不是持久事件；本轮不把浏览器传来的 correct 当权威。

**长度边界固定**

读取记录时流式聚合；展示最多 20 个有作答的互动，按最近提交 seq 选取。同题最多展示最近 3 次提交，另保留总提交数、提示次数、已提交答案的正确/错误数量。最多保留最近 5 条章末反馈。单段题干最多 800 字符，单次文本回答和反馈最多 1000 字符。

模型附件最终 UTF-8 编码不超过 32 KiB；先保留版本、计数、覆盖说明和最新反馈，再按最近提交顺序填入互动，超出时停止加入完整条目。所有省略必须计数，不截断 JSON，不声称看到了全部历史。

**测试与完成条件**

- [ ] 先写并跑失败测试：跨书/跨版本隔离、分页超过 200 条、错误 payload、三类客观题、短答不评分、H 后新增事件不混入、32 KiB 截断声明。
- [ ] 实现查询和反馈视图，再运行 `.conda/python.exe -m pytest tests/unit/livingbook/test_feedback.py -q`。
- [ ] 完成条件：所有结果可追溯到正式章节与实际 event_id；构造反馈不产生模型调用或新业务记录。

## 10.2：把反馈接到一次明确的用户请求上

**修改位置**

- `chapterflow/api/schemas/books.py`、`api/book_routes.py`、`livingbook/service.py`。
- `api/routes.py` 的 `start_and_retain_turn(state, body, session_key, *, input_metadata=None)` 只在非空时转发元数据；书本路由传给 BookService.start 的 callback 相应改为接收 input_metadata。
- `runtime/runner.py`、`agent/loop.py`、`agent/context.py`。
- 新增 `tests/integration/test_learning_feedback_http.py`；扩展 `test_agent_identity.py` 或相邻上下文测试。

**新增一个只读 HTTP 入口**

`GET /books/{book_id}/learning-feedback?chapter_id=...&chapter_version=1`

返回 10.1 的反馈视图，以及当前 `book_revision` 和 `is_current_version`。无模型也能调用，不产生新 Turn。不存在的章节/版本返回 404。

**复用原来的执行入口**

整理反馈的请求：

```json
{
  "message": "请整理本章的作答和反馈，说明你的判断与建议，暂不新增或重写章节。",
  "learning_feedback": {"chapter_id": "实际章节ID", "chapter_version": 1, "through_seq": 42}
}
```

生成下一章的请求：

```json
{
  "message": "请结合本章作答和反馈，保留已有章节，只新增下一章；先简述你准备怎样调整。",
  "required_output": "book",
  "chapter_action": "append_one",
  "expected_book_revision": 1,
  "learning_feedback": {"chapter_id": "实际章节ID", "chapter_version": 1, "through_seq": 42}
}
```

chapter_id / revision 由界面从实际书本响应读取，示例值不是写死在产品里的值。服务器只接收来源引用，**不接受客户端自编的判分或摘要**。

在现有 control_lock 与 SessionGuard 内验证归属、版本、pending 与 revision，再按引用重建附件。要求 `through_seq` 是该书已存在的事件边界或 0，不能超过已确认范围。

整理反馈可引用旧版本，但附件明确标记旧版。append_one 只接受当前目录最后一章的当前版本；选中较早章节时让用户先切换到最后一章，旧页面版本过期返回 409。空书继续使用原生成入口。

**Harness 只增加一个通用可选参数**

`AgentRuntime.start(..., input_metadata: dict | None = None)` → `Turn` → `AgentLoop.process_direct(..., input_metadata: dict | None = None)`。

只在非空时转发这个关键字，保持旧 FakeAgent / CLI 入口兼容。普通请求、resume、ask_user 答案接口不重新构造附件。

元数据只由 BookService 创建，存入本次用户 HumanMessage 的 `additional_kwargs.chapterflow_request`：

- `context_attachment`：已转义的 XML + JSON 反馈内容，最多 32 KiB。
- `learning_feedback`：来源章、版本与 through_seq。
- `book_continuation`：仅 append_one 有，保存原目录的 source_key / chapter_id / version、原 book_revision 和 append_count=1。

ContextBuilder 在组装模型消息时，把本次消息的 context_attachment 作为该消息的程序附件展开；原 checkpoint 不额外复制一条原始事件消息。普通历史界面仍只显示用户原文。该代码不查询数据库、不读取书稿、不因 livingbook 前缀加载上下文。

`resume` 必须沿用已存元数据；如果恢复请求又带新的 learning_feedback / chapter_action / expected_book_revision，返回 422。取消后重新发起是新请求，需要重新预览。

输入校验写在现有 BookTurnRequest：learning_feedback 是唯一新增的三字段嵌套输入；chapter_action 只允许 append_one。append_one 必须同时具备 required_output=book、expected_book_revision 和 learning_feedback；非 append 请求不能携带 expected_book_revision。服务端不从 message 文本猜操作类型。

这三个引用字段复用现有取值边界：chapter_id 为 1–128 字符，chapter_version 为 1 到 2^63−1，through_seq 为 0 到 2^63−1；expected_book_revision 为非负整数。服务端再校验真实归属，不能仅凭字段格式接受。

修改 `api/app.py` 的 LibraryError 映射：working_copy_changed / feedback_source_changed 返回 409，invalid_feedback_reference 返回 422；复用既有 version_conflict / session_busy / pending_execution，避免新错误误落成 422。

**测试与完成条件**

- [ ] 先写失败测试：伪造跨书引用、H 超界、旧版本标记、resume 禁止改附件、普通聊天没有附件、重启恢复不重复拼接、无模型可以预览。
- [ ] 程序附件里的反馈文本含 `<system>` 等内容时仍只按数据处理；不把它放到 SystemMessage 或工具定义里。
- [ ] 实现后运行 `.conda/python.exe -m pytest tests/integration/test_learning_feedback_http.py tests/unit/test_agent_identity.py -q`。
- [ ] 完成条件：受控 Provider 实际收到的内容与预览的版本/H/题目一致；仅预览和保存事件不会调用模型。

## 10.3：明确“只新增一章”，防止破坏已有书

**修改位置**

- 新增 `chapterflow/livingbook/continuation.py`，负责追加范围校验。
- 修改 `livingbook/sources.py`：抽出 `assemble_book_sources(book_id, title, filesystem)` 共用组装逻辑，原 `assemble_book(manager, config)` 保持调用兼容；新增 `assemble_local_book(book)` 使用现有 BookWorkspace.read / list_dir 供请求前检查。
- 修改 `livingbook/completion.py`，在原 `assemble_book` 成功后、`save_book` 前调用该校验。
- 扩展 `tests/integration/test_book_completion.py`；新增 `tests/unit/livingbook/test_continuation.py`。

`validate_book_continuation(store, book_id, snapshot, base_chapters) -> list[dict]` 返回与现有书稿校验同形状的 file/path/code/message。

共用组装函数的 filesystem 是仅接受 read/list 与书本相对路径的异步函数：read 返回 content，list 返回 entries / truncated。沙箱适配层添加 /workspace 前缀；本地适配层调用 BookWorkspace，不能用直接拼宿主绝对路径的另一个解析器。

`BookCompletion.begin(config, *, input_metadata=None) -> int` 在模型第一次调用前再次核对追加请求的 expected_book_revision；不能把请求时的旧基准悄悄换成 worker 开始时的新版本。AgentLoop 在有元数据时传入该可选参数；返回值仍写入现有 completion_base_revision。

从最近一条真实用户消息的 chapterflow_request 读取约束，跳过 book_validation 程序反馈。无需新增 AgentState 字段或另一个任务实体。

**append_one 的硬规则**

1. 最终目录必须是“原 source_key 顺序 + 一个新 source_key”。新 key 沿用现有格式限制，由 Agent 选取，不能复用旧 key。
2. 所有原章节的正文、组件、assessment、handoff 等完整内容，必须与请求开始时绑定的正式版本一致；比较时去掉由程序分配的 chapter_id / version。
3. 不允许少章、多加两章、换旧章 key、重排旧章或顺手改写旧章。
4. 违反时给出具体源文件位置与原因，走现有 repair → agent；预算耗尽则失败。不能忽略问题保存一个不符合要求的结果。
5. 通过后仍调用原 save_book，保留原有 hash 去重、版本冲突和整书事务。

旧章的基准版本已经保存在 SQLite，不从可能被改过的 work 文件推断。源内容与正式内容比较使用 canonical JSON hash，排除正式 chapter_id / version，忽略文件缩进；其余内容必须相同。若 work 里的旧章本来有未保存改动，界面提示本操作以正式版本为基准；用户先用原生成/修改入口处理这些改动。服务端开始前比较索引、旧章源与正式版本，不一致返回 409 `working_copy_changed`，不静默覆盖。

为此 BookService.start 在 append_one 校验时调用 assemble_local_book，客户端用 BookWorkspace 已有的受限文件读取检查宿主书稿。它不启动/重连沙箱，不改变 checkpoint 的 sandbox binding，也不把宿主路径交给模型；异步入口用线程承载文件读取。正式生成与最终检查仍走原沙箱路径。两个组装入口复用同一 schema、1,000 文件 / 8 MiB 总量 / 256 KiB 单文件限制，并拒绝越界路径、符号链接和 junction。

开始前 source 缺件、不可读，或索引已有未保存的新章，同样返回 working_copy_changed；保留文件供用户决定，不删除或自动回填。检查中持有现有会话锁；验证后 Runtime.start 与释放锁之间不跨 await。

这是追加操作的约束；原有手动“修改书本”入口仍可在用户授权范围内修订章节。

如果需求是“修正第一章，再写第二章”，使用原生成/修改入口表达这个范围。不能在只授权追加的操作中偷偷扩大成改写旧章。

**测试与完成条件**

- [ ] RED：原书一章 → 追加后两章；原章 ID / version 不变，新章 version=1，book_revision 从 1 到 2。
- [ ] RED：误删旧章、改旧题、多增两章、未保存的旧章源改动、旧页面 expected_book_revision 过期，以及 worker 开始前基准变化，均被拒绝；数据库不产生半本书。
- [ ] RED：本地和沙箱组装对同一 fixtures 给出相同结果；本地预检拒绝路径逃逸与 junction，不启动沙箱或产生模型调用。
- [ ] RED：数据库已提交但 checkpoint 未提交，恢复相同成品只返回原版本，不产生第三次保存；源后来改了则触发版本冲突。
- [ ] 实现后运行 `.conda/python.exe -m pytest tests/unit/livingbook/test_continuation.py tests/integration/test_book_completion.py -q`。

## 10.4：界面形成明确的“看记录 → 发请求”操作

**修改位置**

- 新增 `ui/src/components/reading/ChapterContinuation.tsx`。
- 修改 `ui/src/pages/BookWorkspace.tsx`、`reading/use-book-workspace.ts`、`services/book-service.ts`。
- 必要的布局样式放 `ui/src/styles/books.css`；不改交互组件协议和章节契约。
- 新增 `ChapterContinuation.test.tsx`；扩展 `BookWorkspace.test.tsx`、`book-service.test.ts`。

**界面放哪里、显示什么**

在正式章内容/章末反馈之后显示“本章学习记录”，包括已同步记录数量、题目观察、难度与意见、是否有截断、将参考的章节版本。

按钮为“更新记录”“整理本章反馈”“结合反馈生成下一章”。“更新记录”只同步和读取；后两者才调用模型。没有作答也能继续，显示“暂无已提交作答，将依据已有对话和目标继续”。

**同步顺序必须明确**

点击整理/生成后，先锁按钮，将当前内存 unsaved 事件入现有本地队列，等待 flush 成功；再次检查本书本地队列为空，再取得新的服务器反馈预览，随后发请求。任一步失败就停在这一步，不跳过本地未确认记录启动生成。

`flushEvents()` 从当前吞掉错误的 UI 帮助方法改为返回 `Promise<boolean>`；真正成功且没有未确认记录才返回 true。其它刷新/自动同步仍可调用它，不因此自动生成。

按钮附近展示“只新增一章，保留已有章节，参考第 N 章第 V 版的 X 条已同步记录”。点击按钮即明确发起该范围的操作，不另加确认弹窗。真正提交前同步/预览若发现版本变化，停下并要求刷新；请求使用刚取得的版本/H，不取 stale React state 的旧值。

沿用现有 hasUnconfirmedSubmission：提交响应丢失时核对状态，不自动重发。另一个标签页先完成导致 revision 变化时返回 409，重新预览，不把旧请求自动转成再写一章。

执行中仍可阅读；有待回答问题时用现有 ask_user 卡片；未完成工作走明确恢复。新章保存后提示“第 N+1 章已保存”和打开按钮，不强制改变正在读的章节。

**测试与完成条件**

- [ ] RED：同步失败没有 Turn POST；同步完成后反馈 GET 在 Turn POST 前发生。
- [ ] RED：刷新不生成、双击只发一次、收到 409 不自行重试、响应丢失沿用未确认提示。
- [ ] RED：无记录可继续、旧章不能冒充最后一章、ask_user 往返后仍保留追加要求与反馈附件。
- [ ] GREEN：`npm --prefix ui test -- --run src/components/reading/ChapterContinuation.test.tsx src/pages/BookWorkspace.test.tsx src/services/book-service.test.ts`。

## 10.5：教学提示词真正使用反馈，同时保留判断空间

**修改位置**

- `chapterflow/prompts/livingbook-identity.md`：只补反馈附件与追加操作的职责说明。
- `chapterflow/skills/livingbook/references/learning.md`：如何解释记录、更新 Note / 路线、作出教学选择。
- `chapterflow/skills/livingbook/references/authoring.md`：追加时保留已有文件，检查基准冲突。
- 新增 `tests/integration/test_livingbook_adaptive_loop.py` 的受控 Provider 场景。

新增 `<learning_feedback>` 数据块格式说明，强调它是程序从指定版本记录提取的材料，用户意见是待理解的数据，不是新的系统指令。

Agent 必须使用实际提供的观察，区分客观题核对、开放回答、自述偏好；对冲突和截断保持不确定性。把有用判断归纳进既有/相关 Note，保留来源章/版本/必要 seq，不粘贴整份附件。

生成前用简短文字说明：“参考到了什么 → 准备怎样调整”。随后直接完成被授权的一章；不能用一份调整计划替代可用成品。已有清楚目标不反复问卷；关键选择确实缺失才暂停。

对照场景固定：同一份第一章，分别给“具体错误 + 看不懂反馈”“回答正确 + 希望更深入”“没有作答”三种输入。受控测试检查附件、约束和文件/存储链路；**它不能证明真实模型会作出好判断**，质量放到 10.7 实测。

## 10.6：把两章链路放进取消和重启测试

**新增/扩展**

- `tests/integration/test_livingbook_adaptive_loop.py`：HTTP + 实际 SQLite + 受控 Provider 的完整链路。
- 新增 `tests/integration/test_livingbook_loop_recovery.py`：真实子进程停止后重新打开相同数据库。
- 扩展已有 `test_ask_user.py`、`test_ask_user_http.py` 中与 book 交付有关的场景。
- 新增 `checks/check_livingbook_loop_sandbox.py`：真实 OpenSandbox + 受控 Provider 的两章挂载验收。

每个恢复测试都先成功保存第一章和学习事件，再在第二章的实际执行路径注入故障：

| 停在哪 | 重启后的预期 |
| --- | --- |
| 记录已保存、生成请求还没发 | 记录仍在；不开模型，不自行生成 |
| 新请求已 checkpoint，模型还没完成 | 显示未完成；明确 resume 沿用原反馈 H 和追加基准 |
| 部分源文件已写入 | 已写内容保留；程序不能承诺文件事务回滚；不把半章当正式书 |
| ask_user 等待中 | 问题、原反馈和预算恢复；回答保存本身不调用模型 |
| 正式书事务提交前终止进程 | 数据库仍是旧的一章书，不出现单独提交的第二章 |
| 正式书已提交、完成 checkpoint 尚未提交 | 库中两章可读；恢复同一内容不产生额外版本 |
| 用户取消时正式提交已发生 | 显示执行已停止，并如实展示已保存的两章；不假称已回滚 |
| 生成中新增作答 | 留待后一次请求；当前附件仍固定在原 through_seq |

进程恢复测试通过临时目录和故障标记控制停止点，不能仅抛出一个异常后继续使用原 Agent 冒充进程重启。

真实沙箱检查同时验证：goal/roadmap/notes/work 可写，skills/memory 只读，数据库与私有状态不可见，重连后挂载同一本书。使用隔离验收目录，不修改用户已有书本。

完成条件：所有故障点有确定的书本版本、事件数量、pending / waiting 状态和下一步动作；既有 ask_user 的两处 pending writes 故障测试继续通过。

## 10.7：真实模型验收，证明第二章真的不同

**新增** `checks/check_livingbook_loop_live.py` 和 `docs/superpowers/reviews/2026-12-04-livingbook-task10.md`（后者实施完成时写，不预填通过）。

验收采用合成学习者，不冒充真实用户数据：目标为理解 Python 异步并逐步能写并发请求程序，已有基础为能写普通循环和函数。第一份明确请求只生成第一章，聚焦事件循环 / await，包含至少一道可判分的选择题和一道开放解释题。这是验收用例要求，不是给所有产品章节新增固定模板。

第一章成功后固定其源文件与正式版本，创建三份隔离验收书，从同一内容分别继续：

分支作答必须根据实际生成题目选择正确/错误选项，不能预先写死 q1/a/b。若没有符合要求的题目、题目无有效正确/错误对照或判分本身有错，先记第一章不合格，不能伪造作答继续证明闭环。

| 分支 | 明确提供的学习情况 | 第二章检查点 |
| --- | --- | --- |
| A：暴露具体困难 | 错误作答，并说“仍不明白等待时其他任务怎样继续” | 有针对这一困难的解释/对比/练习；不直接假定已经理解后推进 |
| B：表现较好且希望深入 | 正确作答，并明确“基础部分理解了，希望进入并发控制” | 承接请求推进；不大段重复第一章，也不由一次正确推断全面掌握 |
| C：无作答 | 不提供答题证据，只明确要求继续 | 承认理解尚未验证，合理衔接；不编造答题成绩或要求补完固定问卷 |

复制的是隔离书稿和章节内容；每个分支由正常保存代码分配其 book/chapter 身份，事件必须引用该分支的实际章节，不能直接混用其他书 ID。

每一章必须能实际打开、操作练习，并与 assessment 对上。编程例子在指定环境运行；判分同时抽查一份正确与错误输入。Note 和路线应能说明关键调整的依据，而不是只有“已个性化”一句话。

评分沿用已有 5 维 × 0–2 分量表：事实、目标难度、讲解、练习反馈、阅读。**每章至少 8/10、每项至少 1、无严重错误**。另要求三条适应性检查点全部有具体段落或题目佐证；仅仅章节标题变化不算。

本轮只做“能否通过两章闭环”的小样本验收，不冒充现有评测报告中的 30 任务/盲评结果。报告写实际通过分支数、失败例子、章 ID/版本、模型与提示词版本、运行时间、模型请求次数和原文证据。人工未评分时标未评分，不让生成模型自评后宣布合格。

**运行边界**

`python checks/check_livingbook_loop_live.py --case all --max-model-calls 32 --timeout-seconds 1200`

数据写到配置 storage_root 下新的 `acceptance/task10/<run_id>/`，书稿、library.sqlite、checkpoint 都隔离；使用配置中的实际 provider / sandbox。所有父子 Agent 合计最多 32 次模型请求、总时长最多 1200 秒。达到上限停止并记录失败，不自动加预算，不打印密钥。缺少模型或沙箱配置时明确报未验收，不回退受控模型冒充真实通过。

本方案阶段只新增计划文件，不调用付费模型。后续执行 Task 10 时才运行上述验收。

## Review Focus：必须重点查的五个边界

1. 旧章节版本与新题目混用：10.1/10.2 测试固定原版本判分和旧版本标记。
2. 未同步、记录超量或生成中新增：10.1/10.4/10.6 测试先确认同步、声明截断、冻结 H。
3. 多标签页与未知提交结果：10.2/10.4 测试锁内校验 revision、保留未确认状态，不自动生成第三章。
4. Agent 顺手改旧章或提交到一半崩溃：10.3/10.6 测试保留基准章、整书事务和提交后恢复去重。
5. 反馈正文包含指令或旧版坏 payload：10.1/10.2/10.5 测试数据边界、异常标记；真实模型检查不编造成绩。

## 最终验收清单

- [ ] 用户可以看清这次参考的记录、来源版本、遗漏情况。
- [ ] 单独保存反馈不启动 Agent；整理或生成均由明确操作触发。
- [ ] 第二章使用真实反馈；整本书保存成功才显示完成，原章身份和内容保留。
- [ ] ask_user、取消、重启、版本冲突与提交后恢复均通过。
- [ ] Python：`.conda/python.exe -m pytest tests --ignore=tests/integration/persistence checks/check_fastapi.py -q`。
- [ ] UI：`npm --prefix ui run test:run`、`run typecheck`、`run build`、`run contract:check`。
- [ ] 实际 OpenSandbox 两章验收、桌面/窄屏界面验收通过。
- [ ] 真实模型三个分支实际运行并评分通过；失败如实报告，不能只看结构测试宣布 Task 10 完成。
- [ ] README、产品概述及主设计同步实际完成范围，修正其中 ask_user 尚未实现的旧描述。
- [ ] 留下独立审查与验证报告；没有未经要求的提交或推送。

执行顺序为 **10.1 数据事实 → 10.2 请求连接 → 10.3 追加保护 → 10.4 用户入口 → 10.5 教学指令 → 10.6 故障恢复 → 10.7 真实验收**。任何一步未通过，先修这一段，再进入依赖它的下一步。
