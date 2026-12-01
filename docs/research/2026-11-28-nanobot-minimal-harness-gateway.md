# nanobot 二次开发调研：ChapterFlow 的 harness 与聊天 Gateway

> 后续范围更新（2026-11-29）：用户已明确不保留 LangGraph，直接基于 nanobot 自身的 Harness 删减并二次开发；首版不含 MCP，模型只用 DeepSeek。本文保留历史调研记录，相关旧方向以 [最新设计草案](../superpowers/specs/2026-11-29-nanobot-chapterflow-foundation-design.md) 和 [源码复核](2026-11-29-nanobot-source-verification.md) 为准。

调研日期：2026-11-28。分析对象：[HKUDS/nanobot](https://github.com/HKUDS/nanobot)，固定到提交 [a46217f](https://github.com/HKUDS/nanobot/commit/a46217fbacb1e904a126192553a36bebc313cd17)，提交时间 2026-11-27 16:27 UTC；pyproject.toml 的源码版本为 0.4.2。本文区分上游已存在的机制与 ChapterFlow 建议的适配方案。没有完成生产代码迁移。

## 用户已确认的范围

以下要求优先于此前调研中的临时建议，以及项目里相冲突的早期设计：

| 项目 | 已确认要求 |
| --- | --- |
| 产品目标 | 以当前 docs/chapterflow-overview.md 为准：编写者 + 陪读者，逐章生成与反馈调整 |
| LangGraph | 保留，借用 nanobot 的工具与运行机制 |
| Gateway | 保留适合客户端聊天窗口的接口，其他产品接口沿用 ChapterFlow |
| harness 能力 | 工具调用、文件读写、命令执行、子 Agent、MCP、Skills、长期记忆 |
| 恢复 | 章节生成失败可重试，已保存对话可继续；不要求自动从具体模型/工具步骤续跑 |
| 复杂度 | 删除不需要的功能及其配置、依赖、默认注册，形成容易二次开发的底座 |

因此，之前建议暂不保留子 Agent、MCP、Skills、长期记忆，以及优先替换 LangGraph 的方向均不再适用。保留能力不等于照搬完整个人助理产品。

## 结论

适合采用「保留 LangGraph 外层学习流程 + 提取 nanobot 内层执行机制 + 沿用聊天 Gateway 的协议子集」的结构。

不建议完整安装 nanobot 再关闭功能。也不建议为实现 Gateway 把它的设置页、完整 WebUI、TUI、技能市场、自动任务和安装更新体系一并接入。应从固定版本提取源代码，删去无关分支，再将依赖明确适配到 ChapterFlow。保留 MIT LICENSE 与来源记录。

最终需要的是一个功能完整但边界有限的运行底座。由于用户明确需要 Shell、MCP、子 Agent 和记忆，它不会只剩几十行模型调用；简化重点应是减少系统数量与通用兼容机制，而不是删掉必要的执行控制。

## 推荐运行边界

```mermaid
flowchart TD
    Client["ChapterFlow 客户端"] --> Chat["聊天 Gateway：WebSocket + 历史查询"]
    Client --> API["现有产品 API"]
    Chat --> Dispatch["按角色分发"]
    API --> Graph["LangGraph 学习流程"]
    Dispatch --> Companion["陪读上下文"]
    Dispatch --> Graph
    Graph --> Writer["编写者上下文"]
    Writer --> Runner["共享 AgentRunner"]
    Companion --> Runner
    Runner --> Tools["文件 / 命令 / MCP / Skills / 记忆 / 子 Agent"]
```

图中的「陪读上下文」与「编写者上下文」是两套角色装配，不要求各自成为新的服务或框架。陪读入口也可以包装为小型 LangGraph 子图；是否建图由产品状态需求决定，不必为共用技术栈强行增加一层。

LangGraph 决定学习阶段、诊断等待、路线修订、章节发布与反馈后的下一步。AgentRunner 决定当前任务里何时调用什么工具，直到获得结果、需要重新规划、被取消或达到限制。二者职责不同，可以共存。

不要同时在 LangGraph 节点里再套一个完整的 nanobot AgentLoop，让两者分别负责外层消息调度、自动恢复和下一步路由。也不要在同一次 Agent 执行中同时使用 LangGraph 的另一套 ReAct 循环和 AgentRunner。共享工具与运行机制必须有一个明确的循环所有者。

## 当前 ChapterFlow 的现实基础

已检查当前产品概述、后端设计、backend/README.md、pyproject.toml、main.py、normalize_input.py、Graph State、前端 agent-conversations.ts 与 reading/types.ts、章节系统提示词。

现有后端有 FastAPI、SQLAlchemy/PostgreSQL、领域模型、Repository、Alembic、LangGraph checkpoint 与输入归一化。FastAPI 当前主要提供 /health，业务路由和真实章节 Agent 仍待实现。前端陪读回复目前为本地 demo service，已定义章节引用、消息状态、重试和反馈交接数据。

现有产品数据与 PostgreSQL Graph checkpoint 继续保留，不新增 nanobot SQLite 作为第二套产品/Graph 状态所有者。上游的存储调用需要适配，不能把 SessionManager 原样复制后假设它自动使用 PostgreSQL。

旧 backend-design.md 明确禁止章节 Agent 运行原始命令；用户这次明确要求保留命令执行，这是新的能力范围。迁移实现时需要同步具体角色的工具配置与相关文档。底座具备某工具，不意味着陪读者、编写者和所有子 Agent 无差别拥有全部权限。

工作区已有前端与文档改动；本次没有覆盖这些实现。

## 上游实际结构与耦合

固定提交的 Git tree 有 2,599 个 blob 文件。nanobot/ 下有 588 个 .py 文件，该数字包含随附测试。pyproject.toml 有 45 项核心直接依赖，尚未计 extras 和传递依赖。

| 文件 | 物理行数 | 作用与适配重点 |
| --- | ---: | --- |
| agent/runner.py | 1,572 | 模型/工具循环，已连接上下文压缩、provider 会话状态、checkpoint、消息注入与事件 |
| agent/loop.py | 2,588 | 上游完整外层会话调度，包含 cron、trigger、子 Agent 与恢复协调 |
| agent/context_governance.py | 1,080 | 预算、摘要、工具结果处理；保留必要机制 |
| providers/base.py | 1,735 | 通用 provider、重试与协议状态；不能假设它是一个很薄的基类 |
| providers/openai_compat_provider.py | 1,890 | 多厂商与多 API 兼容；按实际所用模型收敛 |
| channels/websocket/runtime.py | 1,166 | 连接、鉴权、订阅、发送队列与协议分发；依赖完整 WebUI 服务 |
| webui/inbound_commands.py | 1,383 | 聊天命令和大量 WebUI 操作混合 |
| webui/ws_http.py | 1,679 | 历史、设置、市场、自动化、远程连接等 HTTP 分发混合 |
| agent/tools/base.py | 194 | 工具模型可作为主要提取起点 |
| agent/tools/registry.py | 224 | 注册、校验与调用；应删兼容旧协议等无用分支 |
| agent/subagent.py | 1,074 | 包含 inline/background、消息投递、恢复与持久子会话 |
| agent/memory.py | 1,260 | MemoryStore、历史归档、Dream、GitStore、旧版迁移等混合 |

行数包括注释与空行，不是有效代码行。以上文件不是最小可运行文件集合；不能只复制这些文件然后删除其余依赖。

Runner 直接依赖 context_governance、tools.execution、providers.conversation_state、session.summary 等。ContextBuilder 依赖 memory、Skills、MCP、session tools 和 CLI apps。SkillsLoader 内部也会发现插件和 CLI App skill aliases。MemoryStore 构造时会创建 GitStore 并执行旧历史迁移。这些都是删减时必须处理的真实耦合。

## harness：逐项保留到什么粒度

| 能力 | 保留行为 | 应删除或改接的部分 |
| --- | --- | --- |
| 工具循环 | 模型自主选工具、观察结果、继续执行、明确结束原因 | 上游完整 AgentLoop 的 channel、cron、Goal 与 trigger 路由 |
| 工具模型与注册 | 工具名称、参数 schema、边界校验、结果与错误、显式注册 | 插件市场扫描、旧 setter 兼容、用不到的默认工具 |
| 文件读写 | 读取范围、列目录、写入与编辑；请求独立的 workspace/file state | 无关文档格式解析、跨个人助理根目录特权、通用 UI 预览依赖 |
| 命令执行 | 命令、工作目录、退出码、输出上限、超时、取消、子进程回收 | 首版不必保留终端交互会话管理、无限后台命令与跨平台安装器 |
| 子 Agent | 独立上下文、父任务关联、同一 Runner、并发与深度上限、结果归还、取消传播 | 首版不必保留持久 mailbox、跨会话聊天、父回合结束后的独立后台通知 |
| MCP | stdio / Streamable HTTP 连接，工具发现、调用、原始 schema 校验、关闭 | 预置市场、MCP OAuth 设置 UI、自动安装；明确要用 OAuth 的服务再加相关支持 |
| Skills | 本地 SKILL.md 发现、简要目录、按需加载、必要元数据与脚本相对路径 | 技能市场、下载更新、CLI App aliases、通用插件发现 |
| 长期记忆 | 跨会话持久保存、按范围读取、显式写入、来源关联、有限上下文注入 | 不需要为记忆搬 cron、heartbeat、旧版本迁移和完整 Dream/Git 自动维护 |
| 上下文管理 | 预算、工具输出限长、陪读长对话摘要、完整工具调用/结果配对 | 不需要的 provider 原生压缩与历史修复兼容分支 |
| 运行控制 | 轮次与总时限、模型/工具超时、取消、清理、usage 与事件 | 自动 Goal 续跑、复杂失败恢复控制台 |
| 产物校验 | 章节包 schema、有限修复、最终成功后发布 | runner 内不嵌入路线判断和产品数据库写入 |

### 子 Agent 的首版实现建议

保留工具驱动委派：主 Agent 自主决定任务与时机，子 Agent 使用同一 Runner 和独立上下文。首版采用 inline 子任务，可以在父回合内有界并发，等待结果后返回给主 Agent；不要求把执行固定成一串业务 workflow。

保留任务 ID、父 run_id、状态、结果、最大并发、最大深度、角色工具白名单和取消清理。默认不允许无限递归委派。父任务取消时，子模型请求和它启动的命令必须一起取消。

上游 subagent 工具已有 wait 参数，wait=true 会进入 run_inline，但原始 run_inline 仍共用复杂 SubagentManager 生命周期；设置 wait=true 本身不会删除后台模式代码。需要提取 inline 行为并切断 MessageBus announce、后台结果注入、持久 mailbox 等依赖。

客户端可以展示子任务状态。首版不承诺子 Agent 在父回合结束后长期后台运行，或进程重启后恢复执行。这是建议的低复杂度默认值，用户如需上述行为可再扩展。

### 长期记忆的首版实现建议

长期记忆按用户或当前本地实例持久保存；学习任务工作区有任务级记忆，当前回合还有临时上下文。这些范围必须明确，不把所有课程内容永久混进一个 MEMORY.md。

适合保留 nanobot 的 Markdown 常驻记忆 + 按需读取的详细条目思路。首版可以使用有界 MEMORY.md 与 notes/ 条目，提供 memory_read、memory_search、memory_write 一类明确工具；目录命名和工具名尚未作为最终 API 冻结。保留写入来源及更新时间；不依赖向量数据库即可开始。

用户明确表达的稳定偏好，可以在回合结束时由模型提议或通过工具更新；学习能力判断必须继续遵循产品领域模型。不能把“用户说自己懂了”直接变成已掌握证据。跨角色共享记忆时使用原子写入和并发控制，避免文件覆盖。

Dream 是自动整理记忆的一种机制，并不等于长期记忆本身。首版可在用户要求记住、章节反馈确认或运行结束时做事件驱动更新，移除定时 Dream 调度。若暂不提供自动整理，应明确说明记忆更新依赖实际工具调用，不能宣称会自动记住所有对话。

### 文件与命令的边界

文件工具按学习任务工作区限定可访问范围，并正确处理路径穿越与符号链接。工具描述、schema 和结果都属于模型可见契约，精简时应保持行为一致。

working_dir 和命令字符串检查不构成操作系统沙箱。固定提交的 shell.py 对 Windows 存在“sandbox 不支持，按无沙箱执行”的分支；当前开发机是 Windows，迁移时必须保留这一事实，不能把 Linux sandbox 配置描述成 Windows 上已生效的隔离。若实现选择依赖 OS 沙箱，应在不可用时报告能力不可用，或明确使用用户配置的本地执行模式，避免静默改变边界。本文没有实际执行任何 Agent 生成的命令。

## Gateway：保留聊天接口，其他继续使用 ChapterFlow

“客户端感觉”主要来自持久连接、多会话、流式消息、工具进度、子任务状态、停止与重连，不要求采用上游整个 WebUI 或后台服务安装体系。

建议保留 nanobot WebSocket 协议的聊天子集，并将其作为 ChapterFlow 的聊天适配层。可以接入现有 FastAPI 的 WebSocket 路由；实现服务器是否使用原 websockets listener 属于内部装配选择，不应因此另起一整套个人助理服务。

### 聊天协议与 HTTP 读取面

以下是应提取的上游协议/路由，尚未成为当前 ChapterFlow 已实现接口：

| 接口/消息 | 上游已有内容 | ChapterFlow 处理方式 |
| --- | --- | --- |
| WebSocket 握手 | ready、client_id、token；默认路径 / 可配置 | 保留连接语义；路径可放在 ChapterFlow 独立聊天命名空间 |
| new_chat → attached | 创建会话，支持 request_id | 创建时绑定学习任务、角色、章节，避免与任意通用聊天混淆 |
| attach → attached | 重连订阅已有 chat_id | 保留，并返回当前运行状态；重连不自动重跑模型 |
| message | chat_id、content、turn_id 等 | 转为对应角色调用；章节引用、版本与位置通过产品上下文适配 |
| message_accepted | 接受用户消息的确认 | 保留，用来区分“收到请求”与“完成回答” |
| delta / stream_end | 文本流与分段结束 | 保留；不要把分段结束当成整轮完成 |
| message / turn_end | 最终内容与回合结果/usage/失败 | 保留明确终态；避免流式内容重复追加 |
| subagent_task | 子任务状态 | 保留首版子任务状态与归属 |
| 工具活动 | 上游 message.tool_events 及 progress 等投影 | 保留工具名称、状态、必要结果；不输出原始隐藏推理 |
| GET /api/sessions | 会话列表 | 按学习任务与角色筛选，适配现有 PostgreSQL |
| GET /api/sessions/{key}/webui-thread | 历史投影与分页 | 保留历史读取用途，适配自己的消息结构；不照搬完整 UI projection graph |
| /webui/bootstrap | 上游连接元数据与 token | 只提取连接初始化所需字段；不同时暴露整套设置系统 |
| /stop | 上游通用命令体系承载停止 | 保留停止行为，用小型显式控制适配；不为一个停止按钮搬整套 slash command router |

new_chat 的 request_id 在上游主要用于响应关联，不等于持久幂等。message_accepted 的去重也有边界：上游相关路径维护 (chat_id, turn_id) 的十分钟内存窗口。ChapterFlow 如需重启后可靠去重，应接自己的持久消息 ID / 请求 ID，不继承后宣称全局可靠去重。

不需要保留全量 nanobot 原客户端兼容。实现应声明选定的协议子集，对不支持的 action 明确返回错误；客户端可复用消息交互方式，产品页面保持现有布局。特别是原样使用它的前端时会依赖 bootstrap、能力协商与大量设置接口，不能把几条聊天消息声明成可直接运行完整 nanobot WebUI。

### 必须保留的运行行为

- 同一逻辑会话输入串行；不同陪读会话可以独立执行。章节发布还需任务级版本约束，不能只依赖聊天锁。
- 一个客户端连接可订阅多个会话，但慢客户端需要有界发送队列与明确断线处理，不能无限积累 delta。
- WebSocket 断开只影响订阅，不自动取消后台章节生成；停止必须是明确操作。
- 断线后读已保存历史、结果和运行状态。无需恢复每个未保存 token；历史加载与实时事件必须有版本/顺序去重策略。
- 接受消息、写历史、运行终态与发布章节各自有明确所有者，避免 Gateway 与 Graph 重复写消息。
- 源码的单机 token 握手不提供多用户会话所有权检查；client_id 不是认证身份。若未来提供多用户服务，应在接入层实现真实所有权校验。
- 客户端展示可公开的工具进度、阶段和结果。旧章节提示词禁止展示内部 To-do 与私有推理，应沿用产品要求。

## 状态所有权与恢复

| 状态 | 建议所有者 |
| --- | --- |
| 学习阶段、诊断 interrupt、等待章节反馈 | 现有 LangGraph + PostgreSQL checkpointer |
| 学习证据、路线图、已发布章节、确认后的反馈 | 现有产品表与 Repository |
| 对话消息、角色、章节引用、请求幂等 | ChapterFlow 对话持久化，需补充目前尚未实现的模型/接口 |
| 当前 run 的状态与终态 | 一个 runtime/run manager，使用 PostgreSQL 保存对外查询状态 |
| 当前模型/工具循环 | 一个 AgentRunner；首版失败后重试，不持久恢复每一步 |
| 子任务 | 父 run 管理的有界任务记录，必要结果持久保存 |
| 长期个人/任务记忆 | 明确范围的 Markdown 存储；产品学习状态仍在 PostgreSQL |
| WebSocket 连接、订阅、待发队列 | Gateway 的进程内短期状态 |

保留现有 LangGraph checkpoint 不等于承诺工具步骤 exactly-once。进程中断后 Graph 节点可能重入，因此已发布章节、产品写入和外部写操作必须有稳定业务 ID / 幂等边界。首版将未完成运行标为 interrupted/failed，允许明确重试；已经产生外部副作用的命令不能自动假设“没执行”然后重复跑。

不加入 nanobot SQLite、JSONL 双重显示历史、历史 fork/rewrite 世代迁移等整套存储机制。也不为第一版先上 Redis/Celery。单进程可使用 asyncio task 和会话锁；多 worker 时必须有持久协调，不能直接沿用单进程假设。

## 保留、适配与删除清单

这是一份功能与源码所有权清单，不能当作按目录删除即可工作的脚本。

| 上游部分 | 动作 |
| --- | --- |
| agent/runner.py、context_governance.py | 提取必要执行路径，移除细粒度恢复/provider 兼容等不需要的分支 |
| agent/tools/base.py、registry.py、execution.py、json_schema.py | 保留工具基础并精简配置/发现/兼容层 |
| agent/tools/filesystem.py、shell.py 及必要执行/权限辅助 | 保留；不能只复制工具主体而丢掉安全与清理依赖 |
| agent/tools/mcp.py | 保留工具连接适配；删市场、安装与不需要的 OAuth 管理 |
| agent/skills.py、skill_metadata.py | 保留本地技能加载，移除插件发现与 CLI apps aliases |
| agent/subagent.py、tools/subagent.py | 提取 inline 委派与有界任务管理，移除后台 mailbox/announce/recovery |
| agent/memory.py | 提取持久记忆和按需读取；不要整包引入 Dream/GitStore/旧版迁移 |
| channels/websocket/runtime.py | 提取连接、鉴权、订阅、发送控制；改接自己的 runtime |
| webui/inbound_commands.py、outbound_wire.py、ws_http.py | 提取聊天协议与历史查询，删无关 UI 管理操作 |
| agent/loop.py | 不作为第二个外层学习调度器引入 |
| session/manager.py、sqlite_store.py | 用自己的 PostgreSQL 会话适配替代，不按原样启用 |
| providers/ | 选定实际模型所需 provider/API；其余厂商和 OAuth 兼容移除 |
| 多聊天平台 channels | 删除，仅留下需要的聊天 Gateway 适配 |
| webui/ 前端、tui/、CLI 交互与 desktop launcher | 不纳入 ChapterFlow 产品 |
| cron/、triggers/、goal/、heartbeat 调度 | 删除 |
| 技能市场、CLI apps、Agent plugin 市场与自动安装 | 删除 |
| remote pairing、SSH、多实例代理 | 删除 |
| 更新器、发布签名验证、系统服务安装与旧版本升级迁移 | 不纳入产品底座 |
| 内置 GitHub/weather/tmux 等通用助理技能 | 按 ChapterFlow 实际教学用途选择，不默认保留 |
| 文件格式解析、转录、图片生成 | 当前不在用户要求的底座集合内，按实际产品需求再加 |

## 目标组织方式与落地顺序

建议仍在现有 backend/src/chapterflow 中开发，不同时维护第二个独立完整后端。按行为设置少量模块：runtime/ 管 Runner、run lifecycle、上下文、子任务与记忆；gateway/ 管聊天协议与连接；tools/ 管文件、命令、MCP；agents/ 保留现有学习流程及角色上下文。只在实际有实现时创建文件，不增加空包和层层 Interface。

适配顺序：

1. 完成上游源码获取并固定提交，记录保留来源与许可证，保存当前工作区改动。
2. 从工具模型、Registry 和 Runner 主路径做一个可运行的最小执行链，不改动学习业务阶段。
3. 接入文件/命令、MCP、本地 Skills、长期记忆与 inline 子 Agent；每项同时删除其不需要的配置与导入。
4. 接入聊天 Gateway 协议子集，复用现有 FastAPI；以自己的聊天客户端验证，不先搬 nanobot WebUI。
5. 将编写者 Runner 接到 LangGraph 的写作节点，陪读接到章节上下文；产品反馈经确认进入现有学习循环。
6. 适配 PostgreSQL 对话与运行状态，保留 Graph checkpointer。删除不需要的 nanobot 存储和恢复路径。
7. 按真实用户路径验证：工具参数纠错、文件边界、命令取消与子进程回收、MCP 关闭、Skills 按需加载、记忆跨会话、子 Agent 结果与取消、聊天断线重连、失败重试、发布幂等。
8. 检查导入闭包、依赖清单与默认注册，确认删除的是代码而非仅关闭开关；运行相关现有检查。

没有真实模型与 MCP 配置时，可以先用受控 provider 和测试 MCP server 验证运行契约；这些不替代真实服务冒烟验证。最终应单独报告真实模型、命令执行模式和 MCP 连通性是否验证。

## 本轮实际完成与限制

本轮完成最新固定版本的源码调研、产品文档核对、用户粒度收敛和本地核心源码留存。

本机 git clone 因 GitHub DNS 解析失败而未成功；没有完整仓库或上游 Git 历史。通过 GitHub 接口读取固定提交的 38 份选读文件，保存于 .upstream/nanobot-source-snapshot/，并按 Git blob SHA-1 校验。该目录是完整性可核验的部分阅读快照，不是可运行精简 fork。其 manifest.json 记录来源、提交与文件哈希；缓存目录由自身 .gitignore 忽略。

没有删改现有后端实现，没有声称工具、Gateway、子 Agent、MCP 或记忆已经接通。网络可用后应先取得完整源码再做可运行删减，不应把不完整快照当成依赖安装。

## 原始来源

- [架构与职责边界](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/docs/architecture.md)
- [WebSocket 客户端协议](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/docs/websocket.md)
- [AgentRunner](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/agent/runner.py)
- [子 Agent 工具与 wait 模式](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/agent/tools/subagent.py)
- [子 Agent 管理](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/agent/subagent.py)
- [记忆实现](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/agent/memory.py)
- [本地技能加载与插件耦合](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/agent/skills.py)
- [聊天入站处理](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/webui/inbound_commands.py)
- [客户端 HTTP 接口](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/webui/ws_http.py)
- [命令执行](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/nanobot/agent/tools/shell.py)
- [项目元数据与依赖](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/pyproject.toml)
- [MIT LICENSE](https://github.com/HKUDS/nanobot/blob/a46217fbacb1e904a126192553a36bebc313cd17/LICENSE)
