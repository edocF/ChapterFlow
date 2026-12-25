# Livingbook Agent：可编辑书稿与数据库成品

> 历史设计。ChapterFlow 现以逐章生成高质量教程为目标。本文涉及选择题、掌握度和自适应续章的设计属于早期方案。以[现行产品方向](../../chapterflow-overview.md)为准。

更新于 2026-12-04。Task 1–9 与 ask_user 已实施。Task 10 已接通指定版本的反馈附件、明确发起的下一章生成和整书保存。验收状态见 [Task 10 验收记录](../reviews/2026-12-04-livingbook-task10.md)。

执行范围见 [改造计划](../plans/2026-12-01-livingbook-local-files.md)，验证与历史修正见 [Review 记录](../reviews/2026-12-01-livingbook-task1-4.md)。

## 业务流程

Agent 先通过自然聊天理解用户想法、目标、已有基础和偏好。信息足够、用户要求开始时进入生成；生成可以在一次执行中完成，后续再按需要修改。执行回合只是技术机制，不用它强制划分教学阶段，也不预设固定问卷。

目标、路线、Note 都是可编辑书稿。路线组织学习意图并索引 Note；同一 Note 可以被多个节点引用。Note 用 Markdown 自由表达理解、能力判断、依据和教学考虑，不单独建设能力、证据或草稿实体。

## 存储分工

| 内容 | 位置与现状 |
| --- | --- |
| goal、roadmap、Note、章节源文件 | 本地可编辑工作区，直接挂载给沙箱 |
| Agent 对话、工具消息、执行恢复 | 已有 SQLite checkpoint |
| 用户作答、反馈 | 真实界面通过待同步批次写入 library.sqlite；收到确认后移除批次，不导出书本 Markdown |
| 最终书和正式章节 | library.sqlite；整书校验和事务保存已实现，不建立 published 文件归档 |
| manifest、托管保存历史、私人批注 | 工作区外的程序状态目录，不挂载 |

不重复复制聊天原文、作答或反馈作为书本 records。Note 可归纳观察，不维护另一套原始流水。当前已有的 PostgreSQL 产品维护代码暂留，新路径不依赖它；正式书、章节版本和学习事件已由 Task 5/6 保存在本地 SQLite。

## 目录和挂载

```text
.chapterflow/
  books/<book_id>/          # 整体读写挂载到 /workspace
    goal.md
    roadmap.md
    notes/*.md
    work/
      book.json
      chapters/<key>/
        chapter.json
        components/*.json
        assessment.json
      research/
  state/<book_id>/          # 不挂载
    manifest.json          # 最小书本身份与会话关联，不是成品书索引
    history/
    annotations/
  runtime/
    checkpoints.sqlite     # 不挂载
  library.sqlite           # 正式书、章节版本和学习事件；不挂载
```

删除 context/、author/、.book-id 和 published/。当前书本工作区整体可读写，goal 与 roadmap 均可由 Agent 编辑。普通 CLI 会话仍使用原来的临时沙箱 /workspace；只有绑定 livingbook:<book_id> 的会话挂载对应持久书稿。

程序状态、数据库、私人批注不在书稿目录内。挂载只由客户端绑定当前书本，模型不能传任意宿主目录。宿主配置和 Docker socket 不挂入工作沙箱。

所有会话同时挂载两类只读资料：`/skills/<name>/` 是目录中选中的 Skill 及其支持文件，用户 Skill 覆盖同名内置 Skill；`/memory/` 是 harness 的长期记忆目录。这些是独立于书稿的只读挂载，不复制到书本目录，也不开放整个宿主 workspace。统一通过 `read_file` / `list_dir` 读取；删除 `read_context` 和 `context://` 引用。Skill 脚本可从挂载路径执行，产物放 `/workspace` 或 `/tmp`。Memory 仍由客户端管理，本轮不增加 Agent 写入长期记忆的权限。

## 目标、路线和 Note

目标是根目录 goal.md 中的当前学习方向，可以与用户继续澄清和修改。路线采用最小 YAML front matter：

```markdown
---
nodes:
  - id: event-loop
    title: 理解事件循环
    intent: 能解释 await 前后的任务交替
    notes:
      - notes/async-understanding.md
  - id: concurrency
    title: 控制并发
    intent: 能限制同时请求数量
    notes:
      - notes/async-understanding.md
---
# 路线说明
根据实际理解调整后续内容。
```

节点 ID 唯一，改标题或重排时沿用身份。Note 路径相对于书本根目录；移除节点不删除 Note。节点可暂时没有 Note，不要求生成前规划完整本书。goal 与 roadmap 都属于工作材料，程序不把它们当成不可编辑的系统指令。

## 提示词和模型上下文

提示词按职责拆分为 XML 文件：`livingbook-identity.md` 保存学习书稿身份、聊天了解需求和文件用途，`generic-identity.md` 提供通用身份，`agent-instructions.md` 保存共用工具与沙箱规则。`ContextBuilder` 和 `AgentLoop` 接受 `identity_prompt` 模板名，创建后按实例固定选择；不根据会话前缀切换。客户端工厂默认读取 `agents.defaults.identity_prompt=livingbook-identity`，也允许创建实例时显式覆盖，后续其他 Agent 使用自己的模板。未知模板立即报错，不静默套用另一种身份。

上下文预览与实际模型使用同一身份，版本记录只包含当前实例实际加载的模板。共享 workspace 的 IDENTITY.md 不再自动叠加；角色内容应迁入各自模板，AGENTS.md、SOUL.md、USER.md、TOOLS.md 等既有共享指令保留。书稿仍按需读取，不因身份拆分而增加自动注入。

删除 book_context 自动加载函数、ContextBuilder 的附加加载回调、RunContext 业务字段和 AgentLoop 的手工消息插入。模型根据已有聊天和任务需要，用文件工具读取 goal、roadmap、相关 Note；不在每次推理时把文件全文再次塞进对话。

ContextBuilder 继续统一组装身份、已有指令/skills/memory、环境时间和对话历史。工具定义是实际能力来源。HTTP 主 Livingbook Agent 可以在遇到关键缺失决策时调用 ask_user，持久暂停到用户实际回答。

提问卡、持久暂停、答案保存、继续和取消使用同一份 checkpoint。[ask_user 设计](2026-12-03-ask-user-tool-design.md)

Task 7 将教学细节分到现有 Livingbook Skill 的 `references/learning.md` 与 `references/authoring.md`。前者处理目标、路线索引、Note、实际收到的反馈和教学选择，后者处理源文件与完成检查；身份只保留职责、边界和条件读取入口。可自主选择例子、顺序和练习，重大目标变更仍与用户澄清。反馈本身不代表要求重写章节或立即生成下一章，用户明确要求的连续工作可以继续。

学习判断区分用户陈述、具体观察与推断。用户明确点击整理或生成下一章时，客户端按指定章节版本和已确认事件序号递送反馈。当前请求及恢复使用同一份附件，矛盾观察保留不确定性。原始记录留在 SQLite，Note 可以存归纳。[Task 10 方案](../plans/2026-12-04-task10-adaptive-loop.md)

## 文件保存与沙箱恢复

托管写入先核对读取指纹，保留工作区外的历史，再用同目录临时文件与原子替换。整个目录挂载后 goal、roadmap 也能原子保存，不需要单文件挂载、原地覆盖或因文件替换而重建沙箱。

exec 可以自由修改书稿，不能声称每次 exec 写入都经过托管历史或版本检查。后续发布对源文件和数据关系做独立校验。取消保留已产生的文件效果。

挂载指纹绑定书本目录、选中的 Skill、Memory 目录和权限；连接时检查实际挂载权限、文件存在及私有目录未暴露。不需要 .book-id 校验文件。布局改变的旧沙箱需显式 reset，reset 只核对所属项目/会话，不能因旧布局不同而无法清理。

## 章节契约和后续发布

沿用现有 ChapterPackage/Catalog。Zod/Catalog 导出共享 JSON Schema 与 Python 包资源，两端使用同一批有效/无效样例。校验整体字段、组件 props、元素图、互动身份、提示与评分关联。短答不强制自动评分，多对一配对沿用现有组件语义。v1 渲染元素明确支持 type/props/children，其他动态结构需后续显式扩展。

契约验证保证结构可渲染、互动可处理，不证明教学事实正确。书稿采用 work/book.json、work/chapters/<key>/chapter.json、components/*.json、assessment.json 分文件组织。现有写/编辑工具在保存前校验当前文件，允许创作中暂时缺少后续引用；生成结束前再组装成现有 ChapterPackage，检查完整引用及互动关联。

Task 5 不增加发布工具、operation_key 或 publication_receipts。客户端在 book 生成的完成位置分配正式身份/版本、整书事务保存，成功后才允许 Turn completed；普通聊天仍可正常结束。保存重试由当前内容 hash 与基础版本处理，不建立 published 文件归档。实现与边界见 [Task 5 方案](../plans/2026-12-02-task5-publish-chapter.md)。

继续保持接口简洁，不增加 DTO 层、OperationContext、PreparedRun、草稿 Repository 或第二套教学执行图。
