# Livingbook Agent 改造计划

> 执行使用 superpowers:executing-plans；本轮范围仅 Task 1–4，完成后由用户 review，再继续。

日期：2026-12-01。本文替代早期 book:// 本地工具后端和大量 DTO 的方案。

**目标：** 在现有客户端中接入本地书稿与持久挂载沙箱，沿用 AgentLoop/Turn/SSE 和互动章节阅读器。

**设计：** [Livingbook 设计](../specs/2026-12-01-livingbook-agent-design.md)。工作书稿采用 Markdown/JSON，成品书入数据库；执行 checkpoint 使用本地 SQLite。

## 约束与简化（2026-12-02 最新 review）

- 书稿根直接放 goal.md、roadmap.md、notes/、work/，整体读写挂载到 /workspace；goal 与 roadmap 都可编辑。
- 删除 context/、author/、.book-id、published/。正式书和章节保存数据库，不建设正式文件版本目录。
- 对话由 SQLite checkpoint 保存，作答/反馈不复制为 Markdown；演示事件接数据库仍待后续业务接入。
- state/<book_id> 放 manifest、history、annotations，全部在书稿外，不挂载；checkpoint 仍在 runtime 下。
- livingbook-identity.md 用 XML 标签描述学习书稿身份、聊天了解需求与文件用途；generic-identity.md 提供通用身份，agent-instructions.md 提供共用工具和沙箱规则。实例创建时选择 identity_prompt，删除共享 IDENTITY.md 自动叠加；详细书稿按需读取。
- Skill 与 Memory 独立只读挂载为 /skills/<name>/ 和 /memory/，统一用 read_file/list_dir；移除 read_context 和 context://。用户 Skill 继续覆盖同名内置版本。
- 不增加 DTO 层、OperationContext、PreparedRun、能力项或 Draft 模型。当前不提前实现数据库发布或 ask_user 产品工具。

## 当前文件布局

```text
.chapterflow/
  books/<book_id>/           # 整体可写挂载
    goal.md
    roadmap.md
    notes/
    work/chapters/
    work/research/
  state/<book_id>/           # 不挂载
    manifest.json
    history/
    annotations/
  runtime/checkpoints.sqlite
```

## Task 1：本地 checkpoint 与启动

Files：修改 chapterflow/config/schema.py、session/checkpoint.py、session/lock.py、agent/factory.py、api/app.py、cli/commands.py、pyproject.toml、.env.example；更新旧 checks 配置，新增 checks/check_local_checkpoint.py。

接口：Config.storage_root / checkpoint_path；open_checkpointer(path: Path)、setup_checkpoints(path: Path)；SessionGuard().hold(session_key)。

- [x] RED：无数据库配置、关闭后 pending 恢复、跨 Guard 的同 session 排他测试先失败。
- [x] 改用 AsyncSqliteSaver；所有活跃 CLI/Gateway/checks 路径不再调用 PostgreSQL checkpoint。
- [x] Settings.database_url 可选，旧产品 SQLAlchemy/psycopg 维护依赖暂留。
- [x] GREEN：tests/unit/test_local_checkpoint.py、tests/integration/test_local_startup.py、现有 config/health/gateway 测试通过。

检查：`.\.conda\python.exe -B checks/check_local_checkpoint.py`。

## Task 2：文件工作区

Files：新增 chapterflow/livingbook/__init__.py、workspace.py；tests/unit/livingbook/test_workspace.py。

接口：create_book(root, title=..., goal=...)、list_books(root)、BookWorkspace(root, book_id)。read/write/update_goal/view 返回普通字典，不另建公共 DTO。

- [x] RED：创建书本、保护目录、路径越界、共享 Note 测试先失败。
- [x] 建立分区目录；manifest 只维护身份、会话与章节索引。
- [x] 托管保存使用内容指纹、历史快照、同目录临时文件与原子替换；不创建原始对话、作答或反馈的 Markdown 副本。
- [x] YAML safe_load 校验最小路线；无效托管写入拒绝，手工改坏的路线保留原文并返回警告。
- [x] GREEN：工作区测试通过；Windows 长路径问题已修复。当前环境不允许创建目录 symlink，该实测用例明确 skip，其他路径测试运行；Windows junction 已在本机权限环境单独实测通过。

注意：这些是客户端托管文件操作；不注册另一组绕过沙箱的 Agent 文件工具。

## Task 3：扁平工作区挂载和文件工具

Files：chapterflow/sandbox/mounts.py、manager.py、gateway.py、remote_files.py、livingbook/workspace.py、agent/tools/filesystem.py、prompts/livingbook-identity.md、generic-identity.md、agent-instructions.md，以及对应测试与 checks/check_book_mounts.py。

- [x] RED：扁平目录、隐私移出工作区、整个目录读写挂载、原子替换路线不改变绑定的用例先失败。
- [x] 当前书稿根整体挂载到 /workspace；普通 CLI 维持原沙箱行为。
- [x] 目标、路线、Note、源文件都可编辑；文件工具保留最近读取指纹和原子保存。
- [x] 程序状态与私人批注移出挂载根；遇到未搬迁的旧目录拒绝挂载，避免泄漏。
- [x] 删除 .book-id 校验，使用会话/挂载配置及真实可写性检查；旧布局仍能 reset。
- [x] 删除 book_context 自动注入和无消费方的 call_config；XML identity 描述文件用途和按需读取。
- [x] Skill/Memory 改用真正的只读目录挂载；文件工具统一读路径，写操作限于 /workspace。所有会话绑定挂载指纹，部署脚本只开放书稿和资料根。
- [x] 新布局真实 Docker 验收通过：goal/roadmap 可读写、笔记和 exec 修改落盘、私有状态不可见、冲突拒绝及重建后保留。旧的“只读目标/正式文件目录”验收不再代表当前要求。

最初考虑的只读父目录与可写路线单文件组合被当前 Docker 启动器拒绝；用户明确目标与路线本来就应可写，并确认成品书入数据库，因此取消这一组合及其原地覆盖/文件 inode 绑定逻辑。

## Task 4：共享章节契约

Files：新增 ui/src/chapter/assessment-schema.ts、assessment-validation.ts、contract-fixtures.test.ts、ui/scripts/export-chapter-contract.mjs、chapterflow/livingbook/chapter_contract.py、contracts/fixtures/chapters/*.json、共享与包内 chapter-package.schema.json；修改 package-schema.ts、adapter.ts、LearningRuntime.tsx、ui/package.json、pyproject.toml。

接口：validate_chapter(package) -> list[dict]；issue 只有 path/code/message。已有 parseChapterPackage 继续返回原成功/失败协议。

- [x] RED：两端共用样例先暴露 Python 校验缺失，以及 UI 未验证评分关联的七种情况。
- [x] 从现有 Zod/Catalog 导出 JSON Schema，含组件参数与 assessment；同一导出器生成共享文件和 Python 包资源。
- [x] 校验章节 envelope、组件 props、根节点、元素引用、环/孤立元素、答案属性、互动 ID、评分和提示关联。
- [x] 选择/排序/配对核对答案引用；短答与综合任务不强行自动评分。
- [x] GREEN：两端共享 fixtures、原 adapter/renderer、TypeScript 检查通过；contract:check 检查漂移。

检查：`npm --prefix ui run contract:check`；`.\.conda\python.exe -m pytest tests/contract/test_chapter_package.py -q`。契约保证可渲染和交互，不保证教学事实正确。

## Review Focus

1. Windows 路径与目录联接是否越过受限路径；symlink 创建受系统权限限制，junction 已在本机权限环境实测通过。
2. Docker Desktop 的宿主根映射是否与部署脚本一致；实际挂载校验不能用 metadata 标签替代。
3. 已持久化 prepare_sandbox、但重启直接恢复 tools 时，工具是否正确重连。
4. 用户/exec 改动 author 后，文件工具是否拒绝覆盖旧读取版本。
5. 两端规则是否使用同一批样例，生成契约是否随 Catalog 改动而失效。

## Task 5 与后续范围

Task 5：分文件创作与整书保存——现有写/编辑工具即时检查组件文件；生成结束前组装并校验完整 book，通过后在数据库事务中保存，才允许生成完成。不增加发布工具、operation_key 或 publication_receipts。

详细方案：[Task 5：分文件创作、自动校验与整书保存](2026-12-02-task5-publish-chapter.md)，先看文首五点；正文列出文件组织、即时/最终检查、完成节点、事务保存与恢复验收。

Task 5 已实施并验证：[验收与 Review](../reviews/2026-12-02-livingbook-task5.md)。范围包括原 `/turns` 的可选交付要求，未新增书本 HTTP 路由或学习事件持久化。

Task 6：书本 HTTP 入口——复用既有 Turn/SSE 和 SQLite 消息持久化；作答与反馈接入 SQLite；目标修改与中断；不另建执行调度器，不创建书本 records 目录。

详细方案：[Task 6：书本 HTTP 与学习事件](2026-12-02-task6-book-http.md)。已实施：[验收与 Review](../reviews/2026-12-02-livingbook-task6.md)。

Task 7：Livingbook 角色——目标、路线、Note、反馈的教学原则；渐进读取材料，澄清和章节生成，无强制教学阶段图。

已实施：[Task 7 计划](2026-12-03-task7-livingbook-role.md)、[验收与 Review](../reviews/2026-12-03-livingbook-task7.md)。

Task 8：客户端服务——书本读取接口、共用 Turn 传输、断线核对。

已实施：[Task 8：客户端服务接入](2026-12-03-task8-client-services.md)。

Task 9：真实书本 UI——零章节状态、真实路线/Note/章节、反馈回流，保留演示入口。

已实施：[Task 9 计划](2026-12-03-task9-real-book-ui.md)、[Task 8/9 验收与 Review](../reviews/2026-12-03-livingbook-task8-9.md)。

Task 10：两章闭环——反馈影响下一章，完整取消/重启/发布故障恢复及真实模型验收。

Task 5–9 已完成，Task 10 待后续 review。不得恢复已取消的 DTO 层或 book:// 后端方案。不自动开始下一任务、提交或推送。

Review 入口与完整验证结果见 [Task 1–4 Review 记录](../reviews/2026-12-01-livingbook-task1-4.md)。
