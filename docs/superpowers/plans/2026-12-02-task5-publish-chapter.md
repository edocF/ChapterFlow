# Task 5：分文件创作、自动校验与整书保存

> **状态：2026-12-02 已实施并验证。** 本文保留实施步骤与约束，文件名沿用旧链接，内容已替代原发布工具方案。验收见 [Task 5 Review](../reviews/2026-12-02-livingbook-task5.md)。未进入 Task 6，未自动提交或推送。

**Goal:** Agent 使用现有文件工具编写分文件书稿；写入时检查当前文件，生成结束时组装、检查并保存整本可用的 book。

**Architecture:** 书稿在挂载沙箱内创作，客户端为已有写/编辑工具接入校验，并在现有执行图的完成位置接入整书验收。正式书和章节在本地 SQLite 中一次事务保存，成功后才结束生成；不增加模型发布工具或第二套调度器。

**Tech Stack:** 现有文件工具、LangGraph、JSON Schema、Zod/Catalog、SQLite；aiosqlite 声明为直接依赖。

**Spec:** [Livingbook 设计](../specs/2026-12-01-livingbook-agent-design.md)；[Task 6 HTTP 方案](2026-12-02-task6-book-http.md)。

## 先看这五点

1. **删除发布工具设计**：不实现 `publish_chapter`、`operation_key` 或 `publication_receipts`。
2. **组件分别写文件**：book.json 组织章节，chapter.json 描述本章，每个渲染组件单独一个 JSON 文件，assessment 独立保存。
3. **写/编辑时立即检查**：格式或组件参数错误则拒绝保存，返回文件、字段和原因；文件之间暂时缺少引用允许在创作过程中存在。
4. **生成结束前检查整书**：组装为现有 ChapterPackage，验证全部引用、渲染树和互动关联。失败返回 Agent 修正；不向客户端报告生成成功。
5. **整书保存成功才完成**：代码分配正式 ID/版本，在一个 SQLite 事务中保存完整结果。普通需求聊天仍可正常结束，不强制每次对话产书。

## 1. 书稿目录和内容

现有 goal、roadmap、notes、work 的用途不变。新增创作约定：

```text
/workspace/
  goal.md
  roadmap.md
  notes/
  work/
    book.json
    chapters/
      01/
        chapter.json
        components/
          root.json
          explanation.json
          question.json
        assessment.json
      02/
        ...
```

`work/book.json` 只列当前 book 包含的章节及顺序，例如 `{"chapters":["01","02"]}`。章节键是稳定的创作标识，不是正式 chapter_id；修订时保留该键。正式书标题沿用客户端管理的书本标题。

章节键和组件文件 ID 使用 `[a-z0-9][a-z0-9_-]{0,63}`，拒绝保留设备名，避免 Windows 大小写别名和文件名特殊语义造成重复身份。

`chapter.json` 保存 `schema_version/title/learning_goal/estimated_minutes/root/sources/handoff`；例如 `root="root"` 指向本章的 `components/root.json`。其中除 root 外的字段与现有 ChapterPackage 对应，不重复保存正式 ID 或版本。

每个组件文件仍使用现有元素结构：

```json
{"type":"Section","props":{"title":"理解事件循环"},"children":["explanation","question"]}
```

文件名去掉 `.json` 即元素 ID。children 仅引用本章组件 ID，不允许路径、跨章引用或任意文件包含。assessment.json 使用现有 AssessmentMap，允许空对象。

最终组装时，组件集合成为 `render_spec.elements`，chapter.json 的 root 成为 `render_spec.root`；补上代码分配的 chapter_id/version。**正式 ChapterPackage 和阅读器协议不变。**

固定目录规则写进 Livingbook 提示词及配套 Skill。goal/roadmap/Note 不混入正式包；不创建 published、records 或 Draft 实体。

## 2. 两次检查分别负责什么

| 时机 | 检查内容 | 出错结果 |
| --- | --- | --- |
| 写 book.json | JSON、唯一且合法的章节键、列表结构 | 拒绝本次写入；不要求章节目录此时已存在 |
| 写 chapter.json | 元信息类型、必填字段、root ID 格式 | 拒绝本次写入；不要求 root 文件此时已存在 |
| 写组件文件 | type、props、children 结构和受保护答案属性 | 拒绝本次写入；允许 children 指向后续将创建的组件 |
| 写 assessment.json | 各条评分配置自身的结构 | 拒绝本次写入；跨组件答案引用留到整章检查 |
| 结束生成 | 全部文件存在、组件引用、根节点、环/孤立节点、互动/评分关联以及每章正式契约 | 返回自动校验报告，Agent 在同一次生成中修正 |

所有 JSON 拒绝重复对象键、NaN/Infinity（包括数值溢出）、孤立 Unicode 代理项、超过 64 层的嵌套和非预期根类型；路径沿用无越界、无链接保护。组件参数来自现有 Zod/Catalog 导出的规则，不维护另一份手写组件规格。

组件和 assessment 的文件级规则由 `ui/scripts/export-chapter-contract.mjs` 从现有正式 schema 与 props 定义导出为 `chapter-source.schema.json`，根目录 contracts 与 Python 包内各一份；共用现有 `$defs` 和互动元数据。新增的 book/章节源文件结构是创作协议，最终仍调用现有 `validate_chapter` 验收正式包。

单文件沿用 256 KiB、工具单次输入 64 KiB 限制。整书捕获限制 8 MiB、最多 1,000 个源文件；超限返回明确错误，不接受截断后的目录或内容。

## 3. 写/编辑工具怎样接入检查

工具名称、模型参数及普通文件行为保持不变。业务装配入口为 Livingbook 的 `write_file`、`edit_file` 注入 `BookFiles` 文件适配器，仅处理 `work/book.json` 与 `work/chapters/` 下的约定源文件。

- `write_file`：先在客户端检查完整候选内容，再交给原沙箱文件助手进行 revision 检查和原子保存。
- `edit_file`：新增不写文件的 `preview_edit` 内部操作，在沙箱计算完整候选内容和编辑反馈；客户端检查候选，通过后携带预览基础 revision 提交原小 patch，不将整个文件作为 write 输入，保留大文件编辑能力。
- preview 必须验证原有“先读取再修改”条件，返回 `base_revision`，**不推进主 Agent 的读取 revision 缓存**。保存时再次 CAS 检查；预览后文件被用户或 exec 改动则拒绝，不覆盖新内容。
- 校验错误在原文件工具结果中返回 `file/path/code/message`，原文件不变，不生成伪成功结果。
- 无关文件按原流程处理；通用 Agent、只读 Skill/Memory 和后台助手权限不改变。

固定文件助手只增加预览能力，不在 SandboxManager 内塞书本组件规则。不需要向沙箱安装 JSON Schema 校验器或额外挂载业务数据库。

`exec` 仍能修改源文件，因此不能声称所有文件修改都经过即时检查。最终整书验收使用捕获到的完整内容，exec 产生的错误同样无法以成功 book 入库。

## 4. 什么情况下结束生成

### 区分聊天和交付要求

生成入口明确声明本次 `required_output="book"`，普通聊天不设置。它只是本次请求的验收要求，不是问卷阶段、教学状态图或模型工具。

通过现有 Runtime/Turn 传给 Agent，并在 checkpoint 记录该要求及生成开始时读取的 `completion_base_revision`。resume 沿用原要求和基础版本，不在恢复时换一套验收规则。Task 6 的书本 Turn 请求相应增加这一可选要求。

本次交付要求通过现有环境消息告知模型；不会自动读取或注入 goal、roadmap、Note 正文。

### 复用现有执行图

```text
模型 → 有工具调用 → 原工具节点 → 模型
     → 无工具调用
          普通聊天 → 原完成路径
          book 生成 → 整书验收与保存
                        有内容问题 → 自动报告 → 模型修正
                        已保存     → 完成
```

`build_agent_graph` 增加可选的 completion 节点，由 Livingbook 装配入口注入；通用图没有注入时行为保持。通用 Loop 不读取 book 目录、不操作 SQLite，也不增加 book_context。

自动报告使用明确标记为 `chapterflow_internal="book_validation"` 的内部 HumanMessage，正文注明“自动校验结果”，不能冒充用户回答，也不伪造没有调用 ID 的 ToolMessage。Task 6 用户消息投影过滤这种内部报告。

修正继续消耗既有模型调用预算；达到上限仍未得到可用 book 时，本次 Turn 失败并保留工作文件。不能用原默认结束文案把它标成 completed。数据库/沙箱不可用、版本冲突直接作为可恢复错误退出，不让模型通过改写正文去修复基础设施问题。

节点顺序保证：**校验和 DB 提交成功在前，Runtime 设置 completed、发送 turn_finished 在后。** 最终助手文本仍走现有 result 字段，正式结果从书本读取接口获取。

## 5. 整书怎样组装、保存和重试

1. 通过当前书本沙箱读取 book.json，依次捕获声明的章节元信息、组件和 assessment，形成有大小限制的内存快照。
2. 检查固定路径、所需文件、重复键和组件集合；不把未列入 book.json 的临时章节自动加入正式书。
3. 在同一快照上检查所有章节；代码先补内部校验身份，调用现有 validate_chapter。不因保存时重新读取文件而换成另一份内容。
4. 全部通过后开启短 SQLite 写事务，检查基础版本，分配正式 ID/版本，再次验证带正式身份的包。
5. 一次事务保存全部正式章节和书本目录；任一章或 SQL 操作失败，整次回滚，原可用 book 不变。
6. 返回保存结果，之后才完成生成。源文件后续修改不会改变已存正式版本。

没有文件系统与数据库之间的跨介质事务；保存的是已捕获且校验通过的快照。

### 最小持久化

业务 DB 仍使用 `.chapterflow/library.sqlite`，不挂载；对话仍在 runtime/checkpoints.sqlite。使用 aiosqlite 的独立短连接、foreign_keys、WAL、5 秒 busy_timeout、`BEGIN IMMEDIATE`，按 user_version 维护本库迁移。

| 表 | 保存内容 |
| --- | --- |
| `books` | book_id、title、book_revision、当前整书 content_hash、catalog_json、时间戳 |
| `chapters` | chapter_id、book_id、稳定 source_key、current_version；唯一 `(book_id,source_key)` |
| `chapter_versions` | chapter_id、version、完整 package_json、章节 content_hash、时间戳；主键 `(chapter_id,version)` |

没有 publication_receipts 表或独立发布操作 ID。当前目录顺序以 catalog_json 为准，目录读取在一致的只读事务中完成。

- 首次完整 book 的 book_revision=1。相同 source_key 保持章节 ID；标题修改不换身份，内容变化才增加该章版本，未变化章节复用原版本。
- 整书 content_hash 对排序确定的章节源快照及书本标题计算，不含正式 ID/版本；JSON 排版变化不增加版本，章节重排会改变整书 hash。
- 进入事务先检查当前 hash：与候选一致直接返回现有结果，不新增版本。这处理“提交成功、完成节点 checkpoint 尚未写入”的恢复重试。
- hash 不同才检查 `completion_base_revision`。基础版本已过期就冲突，不覆盖另一轮保存；不能自动刷新基础版本后重试覆盖。
- book.json 去掉某章表示新目录不再包含它；保留该章 ID 与历史版本供旧答案关联。源文件缺失但仍被索引引用则校验失败，不擅自删除正式章。
- 取消发生在保存前不提交；短事务已经开始则等待提交/回滚收尾再传播取消。已提交结果保留，不能把取消当成撤销保存。

## 6. 改哪些文件

所有路径相对项目根；以下为本任务的实际改动范围。

| 文件 | 修改 |
| --- | --- |
| 新增 `chapterflow/livingbook/sources.py` | 固定文件组织、文件级校验、整书快照组装；错误包含源文件定位 |
| 新增 `chapterflow/livingbook/files.py` | BookFiles 适配现有写/编辑工具，先检查候选，再 CAS 保存 |
| 新增 `chapterflow/livingbook/completion.py` | 生成入口的基础版本、最终验收、内部修正反馈与整书保存协调 |
| 新增 `chapterflow/livingbook/database.py` | LibraryStore.setup/get_book_catalog/get_chapter/save_book；三张正式内容表和事务 |
| 新增 `chapterflow/livingbook/agent.py` | make_livingbook_agent：选择身份，替换文件工具的后端适配器，注入完成检查；不注册业务工具 |
| `chapterflow/sandbox/remote_files.py`、`manager.py` | 增加 preview_edit；保留原输入限制、无链接检查、读 revision 与原子写入 |
| `chapterflow/agent/graph.py`、`loop.py` | 可选 completion 节点、生成要求/基础版本的 checkpoint 传递、预算用尽失败语义 |
| `chapterflow/agent/context.py` | 环境消息携带当前交付要求；不加载书稿正文 |
| `chapterflow/runtime/runner.py` | 传递可选 required_output；等待 Agent 完成验收保存后才报告 completed；不加调度器 |
| `chapterflow/config/schema.py` | 派生 library_path；无需新增必填配置 |
| `chapterflow/api/app.py`、`cli/commands.py` | 初始化业务库，使用 Livingbook 装配入口；CLI 增加可选 `--output book`，默认仍为普通聊天 |
| `chapterflow/prompts/livingbook-identity.md` | 说明文件组织、创建与修订规则、写入错误修正和 book 生成完成条件 |
| 新增 `chapterflow/skills/livingbook/SKILL.md`、`references/authoring.md` | 按需加载完整文件协议和示例，避免把全部组件规格塞进 identity |
| `ui/scripts/export-chapter-contract.mjs` | 从现有组件定义导出额外源文件校验 schema；原正式协议保持 |
| 新增 `contracts/chapter-source.schema.json` 与包内同名资源 | 文件级校验规则；contract:check 一并检查漂移 |
| `pyproject.toml` | aiosqlite 直接依赖和新增包内 schema 资源 |
| `tests/integration/test_gateway.py`、`test_health.py`、`test_local_startup.py`、`checks/check_fastapi.py` | 业务库/checkpoint 使用临时配置，不写用户书库 |

关键接口保持普通字典：

```python
validate_source(path: str, content: str) -> list[dict]
async assemble_book(manager, config) -> dict  # 有界快照、章节内容和源文件定位
async LibraryStore.save_book(book_id: str, snapshot: dict,
                             *, expected_revision: int) -> dict
```

源文件 schema 的导出、校验器与组装器共同定义创作协议；数据库只接受完整内存快照，不接受任意宿主路径。不会重写旧 PostgreSQL ORM、恢复大批 DTO、添加发布工具或修改阅读器渲染逻辑。

## 7. 实施顺序与验收

### 5.1 文件协议与组件校验

- [x] 先写 `tests/unit/livingbook/test_sources.py`：合法组件可保存、props/答案属性错误被定位、缺失后续引用在文件级允许；整书组装时缺失/环/孤立/评分引用必须失败。
- [x] 运行确认失败，导出源 schema 并实现 sources.py；与现有 ChapterPackage fixtures 交叉验证，要求全绿。

### 5.2 写入前检查与编辑竞争

- [x] 先写 `test_book_file_tools.py`：错误写入和编辑保留原文件；preview 不推进缓存；预览后外部写入被 CAS 拒绝；普通文件与通用 Agent 行为不变。
- [x] 确认失败后实现 BookFiles、preview_edit 与业务工具后端装配，再运行通过。

### 5.3 整书事务保存

- [x] 先写 `test_book_database.py`：一章失败整书不变；相同 hash 不新增；修改一章只增加该章版本；目录重排、去章和旧版本保留；基础版本冲突不覆盖。
- [x] 确认失败后实现三张表与 save_book；关闭重开临时真实 SQLite 再查，要求结果一致。

### 5.4 完成条件与恢复

- [x] 先写 `tests/integration/test_book_completion.py`：聊天可正常结束；生成无成品不能 completed；校验失败在同一预算内修复；耗尽预算失败；exec 坏文件同样被最终验收拒绝。
- [x] 补充提交成功后、完成节点 checkpoint 前退出再恢复，确认不增加版本；取消保存前/事务内两个窗口；关闭重开 saver 和 DB。
- [x] 确认失败后接入可选 completion 节点与生成入口，旧通用图和后台子图回归通过后停下 review。

验收命令：

```powershell
npm --prefix ui run contract:check
.\.conda\python.exe -m pytest -q --ignore=tests/integration/persistence
.\.conda\python.exe checks/check_lesson6.py
.\.conda\python.exe checks/check_lesson7.py
.\.conda\python.exe checks/check_lesson8.py
.\.conda\python.exe -m ruff check chapterflow tests
.\.conda\python.exe -m pyright
```

新增 `checks/check_book_completion.py` 已完成真实沙箱的分文件写入、即时拒绝、大文件小 patch、预览竞争、整书落库和重启验收。Python 183 passed/2 Windows 链接权限 skip，Ruff/Pyright、原执行检查与 UI 64 项测试通过；受控 provider 未调用真实模型服务。

### Review Focus

1. 多文件创作的中间状态不能被完整性检查提前卡死：5.1 固定。
2. 写入检查不能破坏读 revision 或产生预览/保存覆盖竞争：5.2 固定。
3. exec、模型自行结束或预算耗尽不能绕过整书完成条件：5.4 固定。
4. DB 失败不能留下半本正式书，重试不能重复增版：5.3/5.4 固定。
5. 普通聊天、后台助手、既有 SSE 和取消行为不能被 book 规则污染：5.2/5.4 与既有检查固定。
