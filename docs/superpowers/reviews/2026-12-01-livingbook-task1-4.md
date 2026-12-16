> 最新状态见本文末尾“扁平工作区与 XML identity”。此前只读目标、published 文件归档与 book_context 注入的描述是历史记录，已被用户本轮决策替代。

# Livingbook Task 1–4 Review 入口

日期：2026-12-01。代码停在 Task 4，尚未开始发布工具、书本 HTTP、教学角色和真实书本 UI。所有改动保留为未提交 diff，未推送。

## 改了什么

| 范围 | 主要文件 | 行为 |
| --- | --- | --- |
| Task 1 | `chapterflow/session/checkpoint.py`、`lock.py`、`config/schema.py`、`api/app.py`、`cli/commands.py` | SQLite checkpoint；不要求产品数据库；进程内会话排他；全部活跃入口移除 PG DSN |
| Task 2 | `chapterflow/livingbook/workspace.py` | Markdown 书本、最小路线、共享 Note、受限路径、托管保存、不保存原始对话、作答、反馈副本（2026-12-02 修正） |
| Task 3 | `chapterflow/sandbox/mounts.py`、`manager.py`、`gateway.py`、`remote_files.py`、`agent/loop.py` | 当前书本分区挂载；真实只读校验；现有文件工具和 exec；恢复重连和写入冲突 |
| Task 4 | `ui/src/chapter/assessment-*.ts`、`adapter.ts`、`ui/scripts/export-chapter-contract.mjs`、`chapterflow/livingbook/chapter_contract.py` | Zod/Catalog 共享契约；章节图和互动校验；两端共用样例 |

计划：[实施范围和完成项](../plans/2026-12-01-livingbook-local-files.md)。设计：[文件与挂载组织](../specs/2026-12-01-livingbook-agent-design.md)。

## 验证

- Python 离线：109 passed，2 个受限 Windows 链接创建用例 skip；不运行旧 PostgreSQL persistence 集成。
- 其中 Windows junction 在本机权限环境另行实测：通过；symlink 创建仍因 Windows 权限跳过。
- UI：64 passed；TypeScript 与生产构建通过。
- Ruff、Pyright：通过。
- 原检查 4/5/6/7/8/9：通过，包含 7 图检查、5 练习、22 沙箱、20 Runtime、15 子 Agent、10 HTTP 检查。
- 契约：23 份共享 JSON 样例；生成文件一致；人为改坏生成文件时 check 正确失败，随后恢复。
- Wheel：构建成功，从 wheel 内加载契约成功，不依赖仓库根 contracts 路径。
- 真实 Docker：`checks/check_book_mounts.py` 通过只读拒写、文件工具与 exec 落盘、旧指纹覆盖拒绝、销毁/重建后文件保留。

已启动 Docker Desktop，更新的是带本项目标签的 `opensandbox-server` 管理容器，书稿和管理状态 named volume 保留。验收工作沙箱已销毁，测试书稿保留在 `.chapterflow/books/d627064f2d784d029337fb78dffaccb9/`，便于检查 `author/notes/mount.md` 和 `exec.md`。

## 独立检查及修正

独立 reviewer 只读检查后，以下问题已用回归测试修正：后台子 Agent 读取干扰主 Agent 指纹；Python 缺少 URL format 校验；可选渲染结构字段两端检查不一致；无效/缺失/过大/非 UTF-8 路线阻塞修复；记录达到每日文件上限后无法继续；不同线程的会话锁可同时进入；Windows 路线大小写别名绕过校验。旧部署命令已更新，避免缺少数据挂载。

## 实施判断与代价

- 在当前功能 checkout 中工作，保留原有未提交设计文档；代价是 review 范围包含此前文档变更。
- 不做 DTO 层，过程身份沿用现有上下文；后续确实形成公共接口时再定义必要类型。
- exec 可直接修改 author，不能保证每次都经过托管历史或 CAS；只读挂载保护用户事实与正式章节，作者内容在读取和后续发布时验证。
- 配对沿用当前组件的多对一语义，SynthesisTask 是容器；避免为了新校验而破坏已有教材。
- v1 明确只支持 `type/props/children` 元素结构；visible/repeat/slots 暂不接入，后续需要显式扩展契约。
- 调整旧取消检查，让它模拟真正重启后没有 SDK 缓存的状态；缓存失效时仍在真实工具调用时报错，没有宿主执行回退。
- 旧产品数据库与数据暂留，既有 PG 会话没有自动搬进 SQLite；新路径不依赖 PG。

## Review 后再继续

下一步才是 Task 5 `publish_chapter`。当前没有注册该工具，也没有把写入工作 JSON 当成正式发布；界面仍沿用已有演示/通用执行入口。

## 2026-12-02：上下文职责修正

用户 review 后，删除 SandboxManager.book_context 与 RunContext.book_context。新增 livingbook/context.py 负责公开书本材料读取，工厂注入现有 ContextBuilder；后者统一处理附加材料预算与最近用户输入前的消息拼接。AgentLoop 仅传 session_key，每次模型调用重新读取，临时材料不进入 checkpoint。

同时撤回没有消费方的 tool_call_id 配置注入；进度事件和 ToolMessage 原有配对保持。未开始 Task 5。

本次验证：Python 离线 114 passed、2 个 Windows 链接创建跳过；Ruff/Pyright 通过；旧检查 4–9 全部通过。新增覆盖材料位置、原历史保留、预算截断、私人批注不加载、书本隔离、跨调用更新、同回合路线刷新及工具回执配对。UI 与 Docker 挂载实现未修改，前一轮的相应验证记录保留。

## 2026-12-02：取消书本记录副本

按用户要求，删除 BookWorkspace.append_record 及 records/messages、interactions、feedback 目录创建。书本 context 仅保留 goal.md 和 .book-id；author Note 仍是 Agent 的归纳，不是原始对话/作答存档。

Agent 对话历史已由 SQLite checkpoint 保存。演示 UI 的作答/反馈当前仍在 localStorage，后续业务接入应使用 SQLite 消息/事件，不再落到书本 Markdown。本轮没有提前实现新的事件数据库，也没有迁移用户历史。上文关于记录分卷修复的历史检查结果已经被本次简化取代。

## 2026-12-02：扁平工作区与 XML identity（当前状态）

用户明确：goal、roadmap 本来就应可编辑，最终书保存在数据库。当前工作区直接放 goal.md、roadmap.md、notes/、work/，整体读写挂载到 /workspace。context/、author/、.book-id、published/ 均移除。manifest、history、annotations 移到 state/<book_id>/，不挂载，也不再在 manifest 中维护成品章节索引。

旧测试书 d627064f2d784d029337fb78dffaccb9 已核对身份并搬迁；文件冲突会停止，历史和私人批注保留。旧空 published 目录已删除，没有自动迁移或删除正式书数据。一次试验挂载失败时创建的测试书 14da9d5ae74a4487ae5d796c0d62d00b 也已保持新布局，未留下工作沙箱。

移除 livingbook/context.py 自动读取函数、ContextBuilder 的 loader/callback、factory 装配和 AgentLoop 的会话参数传递。identity.md 使用 XML 标签组织稳定身份、先理解想法再按用户要求生成、文件用途和工具原则。模型需要时自行读取文件，不复制聊天/作答/反馈流水，也不把执行 Turn 当教学阶段。

真实 Docker 新挂载检查通过：目标和路线文件可编辑且原子替换；笔记和 exec 修改落盘；私有状态不可见；旧版本写入冲突拒绝；销毁/重建沙箱后内容保留。验证书 99f1b89667fe4d2eb9abc1277c8d8b25 保留供检查，验收工作沙箱已销毁。

设计取舍：最初的只读根＋可写路线文件被 Docker 启动器拒绝；按用户明确的可编辑书稿要求，改成单目录 RW，删除单文件挂载、原地覆盖和 inode 绑定复杂性。代码没有声称成品书已入库，数据库发布仍是 Task 5。ask_user 产品工具尚未实现。

## 2026-12-02：合并 Skill/Memory 文件读取入口

按用户要求删除 read_context 工具、宿主读取实现和 context:// 引用。所有会话将选中的 Skill 目录及支持文件只读挂载到 /skills/<name>/，Memory 目录只读挂载到 /memory/，统一使用 read_file/list_dir；书稿仍整体可写挂载在 /workspace。用户 Skill 覆盖同名内置版本。Agent 不获得长期记忆写权限，也不增加其他业务工具。

同步修改 Skills/Memory 目录提示、XML identity、工具参数与文件路径规则；文件助手只允许读这三个根，写入和工作目录仍限 /workspace。挂载指纹扩展至所有会话，旧挂载配置需 reset，清理仍按项目/会话归属检查。部署脚本只向管理服务开放书稿存储和三个资料根，不开放整个宿主 workspace；本机管理服务已更新，工作镜像已构建。

独立 reviewer 发现空格目录的 mountinfo 转义和隐藏 Skill 目录选中规则不一致，两项均先复现再修正：解析 Linux 八进制路径转义，支持目录已选中的隐藏 Skill。最终无剩余阻碍。

验证：离线 pytest 125 passed、2 个 Windows 链接权限 skip；Ruff/Pyright 通过；checks4、5 exercises、6、7、8 与 context preview 通过。真实 Docker checks/check_sandbox_resources.py 验证文件读取、空格及隐藏目录、同名覆盖、支持脚本、宿主记忆更新可见、文件工具与 exec 的只读权限，以及 /workspace 可写。checks/check_book_mounts.py 回归书稿编辑、冲突、状态隔离及重建持久化通过。资料验收临时文件和沙箱均清理；书稿验收保留 5f8c8cafa59b4bb6879dbfb9e58a8e7e，工作沙箱已销毁。未实施 Task 5，未提交或推送。

## 2026-12-02：按 Agent 区分 identity

用户确认后续还有其他 Agent，各自需要不同 identity。原 identity.md 改为 livingbook-identity.md，只保留学习书稿业务职责；新增 generic-identity.md 作为通用执行身份，agent-instructions.md 保存共用工具、沙箱、Skill/Memory 和环境规则。模板继续使用 XML，不添加书稿自动注入。

ContextBuilder 和 AgentLoop 在创建时接收 identity_prompt，工厂默认从 agents.defaults.identity_prompt 读取 livingbook-identity，也允许显式覆盖同名关键字，因此两个实例可共享配置但使用不同身份。不按 session 前缀选择身份，不增加角色 DTO 或路由注册表；无效名称和未知本地模板在构造时拒绝。共享 workspace 的 IDENTITY.md 不再自动叠加，文件本身不删除；角色内容可迁入对应模板。

CLI 上下文预览读取同一配置；模型追踪与预览的 prompt_versions 只列当前实例实际加载的模板，避免进程全局模板记录混入其他角色。共用 WriteFileTool 描述移除书稿专属规则，业务规则归 Livingbook identity。

RED/GREEN：先复现所有实例共用旧书稿身份、缺少显式选择入口和身份版本列表混入；最终离线 pytest 133 passed、2 个 Windows 链接权限 skip，Ruff/Pyright 通过。实际 AgentLoop 输入与预览一致、两个身份互不混入、未知模板拒绝、共享旧 IDENTITY 不再叠加、三份 XML 与包内资源检查通过。checks4、5 exercises、6、8 与 context preview 通过。未修改沙箱挂载逻辑或 UI，无新增成品发布或产品 ask_user 工具。未提交、未推送。
