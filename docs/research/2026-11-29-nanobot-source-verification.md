# nanobot 源码复核：harness 与聊天 Gateway 的裁剪边界

调研日期：2026-11-29。本文只核验官方上游源码与前一日调研记录；没有阅读 ChapterFlow 现有 harness、Gateway 或其他产品实现，也没有安装依赖、导入执行 nanobot、启动服务或修改上游文件。以下“事实”来自静态阅读，“建议”是裁剪判断，尚不构成实施方案。

## 本轮范围优先于旧报告

本轮讨论已确认首版保留文件读写、命令执行、子 Agent、Skills、长期记忆；子 Agent 可并行委派，但在父主任务内等待结果，不保留脱离父任务的独立后台。MCP 暂不纳入。搜索能力仍应保留，Tavily/Pexels 可以作为普通业务工具接入；“不保留 MCP”不等于“不允许外部 API 工具”。这些是本轮范围输入，不是上游源码事实。

用户随后选择直接提取到 ChapterFlow、保留来源记录并按产品需要维护；模型供应商只保留 DeepSeek。用户进一步明确：不保留 LangGraph，直接使用 nanobot 自身的 Harness 再二次开发，因此应保留并精简 AgentLoop / AgentRunner / 会话 / 上下文的执行链，而不是只提取工具后再套另一套流程框架。本文不冻结目录、类名、数据库表、协议路径或迁移步骤，具体建议见 [底座设计草案](../superpowers/specs/2026-11-29-nanobot-chapterflow-foundation-design.md)。

## 来源、版本与核验方法

- 初始检查时 `.upstream/nanobot` 不存在；旧缓存是 `.upstream/nanobot-source-snapshot`，manifest 声明固定提交 `a46217fbacb1e904a126192553a36bebc313cd17`、38 份选读文件、非完整仓库且不可运行。
- 对旧缓存逐文件执行 `git hash-object --no-filters`，38/38 与 manifest 的 Git blob SHA 一致。这证明缓存内容符合清单，不独立证明清单中的所有远端元数据。
- 随后取得的完整上游 checkout 位于 `.upstream/nanobot`，为 depth-1 clone；本轮独立读取其 HEAD、提交时间、origin 与工作区状态。
- 固定基线为 [`78ab928bdd6090d7dd338c4cbee16cd5780d9663`](https://github.com/HKUDS/nanobot/commit/78ab928bdd6090d7dd338c4cbee16cd5780d9663)，提交时间 `2026-11-29T04:05:17+08:00`，标题为 `feat(mcp): discover tools from a connected server directory (#6824)`。
- origin 为 `https://github.com/HKUDS/nanobot.git`；只读 `git ls-remote ... HEAD refs/heads/main` 返回上述同一 SHA。该结果表示本次查询时的远端 HEAD，不承诺之后 main 不再变化。
- 所有 Git 所有权绕过均使用单次 `git -c safe.directory=...`；没有写全局配置，也没有在此次核验中 fetch/pull。
- 比较旧 manifest 与新提交的 `HEAD:path` Git blob，38 个已缓存路径中 7 个变化：runner、loop、context、registry、execution、mcp、subagent。其余 31 个 blob 相同。比较使用 Git 对象，避免 Windows checkout 的 CRLF 转换制造假差异。

可信规模统计：当前固定提交共有 **2,604 个 blob 文件**，`nanobot/` 下 **590 个 `.py` 文件**；后者包含随包测试，不是纯生产核心。`pyproject.toml` 的源码版本仍为 **0.4.2**，核心 `dependencies` 数组为 **45 项**，未计 extras 与传递依赖。这些是完整上游规模，不能当作裁剪后的工作量或设计目标。[源码树][tree]、[元数据][project]

旧报告的 2,599/588 属于旧提交口径；本轮未重新获取旧完整 Git tree，因此不将那两个数作为重新核验后的事实。也不以某文件的物理行数决定应该留下几个模块。

## 核心结论

**上游存在可借鉴的清晰行为边界，但这些边界尚未形成能直接复制、独立安装的“小 harness 包”。** 只复制 `AgentRunner`、Registry 和几个工具文件会留下大量实际导入与装配耦合。旧报告建议围绕执行行为提取、避免带入完整个人助理产品的大方向成立；需要修正具体依赖归属及首版范围。[Runner][runner]、[ContextBuilder][context]、[工具装配][loader]

最有价值的提取对象是 nanobot 自身“会话与任务调度 + 一个模型/工具循环 + 显式工具注册与执行 + 有界上下文与运行控制”的执行链。Skills、记忆和子任务仍要留下，但不要求同时留下插件市场、Dream/Git 自动维护、持久子会话或完整多平台调度。这里是建议，不是声称这些系统现在已经解耦。

## Runner 与 Loop：真实边界和导入代价

| 核验项 | 源码事实 | 对粒度讨论的含义 |
| --- | --- | --- |
| `AgentRunner` | `run(AgentRunSpec)` 接收消息、工具注册表、LLM runtime、轮次限制、hook 等；返回消息、工具事件、usage、stop_reason 等 | 它是模型/工具循环的行为起点，不是完整服务入口 |
| `AgentLoop` | 接收 bus 消息、选择 session/workspace、构造上下文、装配 hooks、调用 Runner、投递回复；还处理队列、锁、命令、恢复等 | 可以借鉴其必要生命周期行为；原样引入会带入上游产品调度 |
| Runner 的扩展面 | Spec 已包含 checkpoint、provider_state、历史摘要、原生压缩、消息注入、continuation 与 reply_target | 不需要逐步恢复/Goal 续跑时，可删相应行为和字段，不能仅把回调设为 None 就称已裁剪 |
| 运行限制 | 普通轮次限制存在；达到限制后还可能走收尾模型请求或调用方 continuation | 保留明确的终态与总时限语义，不能把 max_iterations 直接宣传为严格模型请求总数 |

来源：[架构说明][architecture]、[Runner Spec/Result 与执行][runner]、[Loop][loop]。按用户最新方向，直接保留并精简 `AgentLoop` 中会话、上下文、锁和生命周期职责，由它与 Runner 组成唯一执行链；不引入 LangGraph 外层。本轮未审查 ChapterFlow 的实际实现。

以下是读取到的实际源码链，不是“这些能力都必须启用”的清单：

```text
runner -> context.TranscriptInput -> memory / skills / mcp / sessions / CLI apps
runner -> context_governance -> provider conversation state / session summary
runner -> tools.execution -> tool_search -> mcp.MCPToolWrapper
runner -> tools.message.capture_message_reply -> bus / delivery / workspace scope
registry -> tools.context -> config.network
```

前两条和 message 相关链在旧快照已存在；execution → tool_search 是最新源码新增路径。`TYPE_CHECKING` 下的类型导入不等于运行时加载；表中列的是实际顶层导入路径。构造副作用还需另看：例如导入 memory 不等于创建 GitStore，但 `ContextBuilder.__init__` 确实会构造 MemoryStore，后者构造 GitStore 并调用旧历史迁移。[Runner][runner]、[Context][context]、[执行][execution]、[tool_search][tool-search]、[记忆][memory]

**建议：** 保留必要数据与行为，收窄这些路径；避免为了一个 `TranscriptInput` 类型连带沿用完整上下文产品装配，也避免另外再建立一套覆盖所有上游概念的通用接口框架。

## 工具 Registry、Provider 与 Context

**Registry 不是发现器。** `ToolRegistry` 负责注册/注销、schema 列表与缓存、名称解析、参数校验、调用与错误转换；`prepare_call` 仍有旧 setter 兼容以及 JSON 字符串/arguments 包装处理。最新版还增加按名称禁用工具的 live view。它自身没有插件市场扫描。[Registry][registry]

内置模块扫描、`nanobot.tools` entry points 发现、按 scope/config 默认加载位于 `ToolLoader`。官方 architecture 的 Tools 表把 Discovery 标到 registry.py，与当前实现归属不一致；判断裁剪边界应以 loader.py 源码为准。旧报告“Registry 删除插件市场扫描”的措辞应改为“装配层移除不需要的自动发现，Registry 保留显式注册”。[Loader][loader]、[架构 Tools 段][architecture]

`Tool` 不只是名称与 execute：还定义 schema/校验、read_only、concurrency_safe、exclusive、配置工厂与 runtime-context provider。schema 校验实际调用 json_schema.py，使用 jsonschema、referencing、regex；不能因 base.py 顶部看起来主要是标准库，就称其运行闭包无外部依赖。[Tool][tool-base]、[JSON Schema][json-schema]

**Provider 需要按实际 API 选取。** `providers/base.py` 同时包含请求/响应类型、provider conversation state、流式接口、安全调用、重试、usage 与错误识别；openai_compat_provider.py 又依赖 ResponsesBackend、模型能力、图片输入与 provider registry。二者都不是一层很薄的 SDK 包装。[Provider base][provider]、[OpenAI compatibility][openai-provider]

**建议：** 按已确认的 DeepSeek 服务提取对应流式/工具契约，不复制其他厂商与 OAuth/多协议兼容分支，不先定义一个比当前需求更大的 provider 插件体系。设计建议首版只接 Chat Completions；模型具体型号和真实鉴权尚未配置，未调用真实 API。[DeepSeek 官方接入说明](https://api-docs.deepseek.com/)

DeepSeek 的工具调用不能当作纯文本补全处理：工具调用与结果 ID 需要配对；思考模式携带工具时，后续请求需要按官方要求回传 reasoning_content。精简时应保留实际所需的内部协议处理，公开聊天历史和 Gateway 则不展示这些字段。[工具调用](https://api-docs.deepseek.com/guides/tool_calls/)、[思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)

`ContextBuilder` 构造 MemoryStore 与 SkillsLoader，加载 AGENTS/SOUL/USER、常驻记忆、always skills、技能目录与会话摘要；还依赖 MCP/session 工具、CLI apps、模板、来源记录与 workspace scope。`include_memory=False` 控制提示词注入，不阻止构造 MemoryStore。[Context][context]

**建议：** 保留角色提示词、必要历史、工具契约、Skills 目录与有界记忆注入；摘要是长对话管理行为，和跨会话长期记忆分开讨论。不要让上游个人助理身份文件、插件/CLI App 提示和模型协议状态成为首版默认依赖。

## 五项保留能力的事实与可裁剪部分

| 能力 | 上游事实 | 建议保留的边界；不随之默认纳入的部分 |
| --- | --- | --- |
| 文件读写 | filesystem.py 依赖 WorkspaceFiles、file state、编辑事件、schema 与配置；read_file 还处理 PDF/Office/图片 | 保留读/写/编辑/目录、路径边界和文件状态；格式解析、UI diff 投影按真实需求选择，不能仅复制工具类而丢执行边界 |
| 命令执行 | shell.py 依赖 ExecSessionManager、sandbox launcher、workspace policy、输出和进程生命周期；Windows 分支明确记录 sandbox 不支持时继续无沙箱执行 | 保留 cwd、退出码、输出限制、超时、取消与子进程清理；交互终端/无限后台进程并非“命令执行”必然要求 |
| 子 Agent | inline 与 background 共用管理器、任务状态、Session、工具装配、inbox 和运行资源；均调用同一 Runner | 保留独立上下文、父归属、有界并发、结果/失败/取消；删除独立后台通知、持久 mailbox 与重启恢复需求 |
| Skills | SkillsLoader 能读 workspace/builtin SKILL.md、解析 metadata、检查命令/env、生成目录与按需加载；也发现 Agent Plugin skills 与 CLI aliases | 保留本地目录、必要元数据与按需加载；移除插件市场/CLI App 发现，不把技能内容理解为自动执行脚本 |
| 长期记忆 | MemoryStore 含 MEMORY.md、wiki、journal、旧 HISTORY 迁移与 GitStore；同文件还有归档和 Consolidator | 保留跨会话持久读写与有界注入；Dream、Git 自动维护、旧版迁移和全套 archive/session 配套不是长期记忆的定义 |

来源：[文件工具][filesystem]、[命令工具][shell]、[子任务管理][subagent]、[Skills][skills]、[Memory][memory]。上表“建议”没有确定工具名称、目录命名或持久化 API。

子 Agent 有两个容易误判的点：

1. `SubagentTool` 的 `wait=true` 确实选择 `run_inline`，但 `run_inline` 明确等待“同一个任务生命周期”，仍经 `_create_task`、状态保存、inbox、执行与清理；因此固定 wait=true 只是选择行为，不会消除后台体系的代码依赖。[工具入口][subagent-tool]、[管理器][subagent]
2. 工具执行器只有在允许并发并且工具声明 `concurrency_safe` 时才分批并发；SubagentTool 声明该属性为 true。支持“多个子任务并行、父任务等待”仍需保留实际调度/取消和结果归还，不能仅改变提示词。[执行器][execution]、[子任务工具][subagent-tool]

上游已有限流 semaphore 和资源清理可参考；首版应沿父任务生命周期收敛，不必预设多层递归 Agent 网络。父任务取消后的清理行为必须保留，不能因为不做持久恢复就删掉取消控制。这是本轮范围下的建议。

## 暂不纳入 MCP：要切断导入路径，保留普通搜索工具

上游 MCP 已实现 stdio、SSE、Streamable HTTP；OAuth 分支、网络策略、重连、工具/资源/prompt 包装和应用拥有的连接生命周期都在相关实现中。它并不只是一段 list_tools/call_tool 代码。[MCP][mcp]、[架构生命周期说明][architecture]

最新版本还将 MCP 工具放入每次 run 的搜索视图：`tool_search` 返回 schema，`call_tool` 执行发现结果，并把 server directory 注入上下文；Loop、子 Agent、execution 均接入该机制。即使 MCP 配置为空，复制这些文件仍会保留源码导入链。[搜索视图][tool-search]、[执行器][execution]、[Loop][loop]、[Subagent][subagent]

**建议：** 首版不复制 MCPProvider、tool_search/call_tool 桥和 server directory 路径；普通工具保持显式注册与直接执行。Tavily 的上游实现本来就是 web.py 中通过 HTTP API 搜索，并不依赖 MCP；Pexels 可以按相同普通 Tool 契约接入。本文没有核验 Pexels API、ChapterFlow 已有工具实现或两项服务的实际连通性。[上游 Tavily][web]、[Tool 契约][tool-base]

## Gateway：聊天传输与进程管理是两回事

| 位置 | 已核验职责 | 裁剪含义 |
| --- | --- | --- |
| gateway/runtime.py | GatewayRuntime 继承 ManagedProcessRuntime，处理进程启动/停止、状态、健康、锁、client lease、Windows shutdown | 不是聊天 WebSocket runtime；只要聊天入口不意味着要带入此进程托管体系 |
| gateway/service.py | systemd/launchd 安装/卸载 | 属于分发部署，不是聊天契约 |
| channels/websocket/runtime.py | WebSocketChannel、连接/订阅、握手、HTTP bridge、逐连接发送队列与慢连接断开 | 聊天传输行为的主要参考；它也不是独立可复制的轻适配器 |
| webui/inbound_commands.py | new_chat/attach/message 等入站命令，也处理 fork、临时聊天、附件、工作区等 | 只保留选定聊天动作，不引入完整 router 的功能面 |
| webui/gateway_services.py | 聚合 HTTP、settings、tokens、media、uploads、transcript、workspaces、projection、sessions、automations 等服务 | 证明原 transport 原样使用会带入完整 WebUI 后端装配 |

来源：[进程 runtime][gateway-runtime]、[服务安装][gateway-service]、[WebSocket runtime][websocket]、[入站命令][inbound]、[GatewayServices][gateway-services]。

聊天可借鉴 `ready`、new_chat/attach、message_accepted、delta/stream_end、message/turn_end、工具/子任务事件及重连查询；这是协议语义子集，不能声称由此直接兼容完整上游 WebUI。官方 AGENTS.md 也说明只支持同版本客户端/服务端组合，协议校验通过并不保证跨版本兼容。[协议文档][ws-docs]、[上游约束][upstream-agents]

保留慢客户端控制很具体：transport 使用逐连接有界队列，限制帧数和累计字节，并在超限时断开连接；不要只复制 WebSocket send 循环而丢掉这项运行行为。连接清理与显式停止任务也应继续区分。[WebSocket 发送与清理][websocket]

**建议：** 为已有产品聊天入口提取订阅、流式投递、停止与历史恢复的必要语义，把上游进程 daemon、WebUI settings、自动化管理和多渠道 bus 装配排除在首版范围之外。具体复用哪些 transport 代码，要等入口与持久化所有权明确后再决定。

## 旧报告的保留、更正与未核验项

- **保留：** Runner/Loop 职责分离、不是复制几个文件即可运行、Skills/Memory/Subagent 有真实耦合、聊天 transport 与完整 WebUI 后端关联、Windows shell 并未获得上游 Linux sandbox 隔离；均有源码证据。
- **更正：** “首版保留 MCP”已经被本轮范围替代；Registry 发现职责应归 Loader；最新 MCP discovery 对执行器/上下文的耦合在旧快照未覆盖。
- **降级为建议：** 旧报告对 PostgreSQL、Graph、对话表、run manager、目录结构、具体工具名等安排不能因本次源码复核自动视为已定设计。本轮未检查产品代码，也未验证旧报告的 ChapterFlow 现状描述。
- **尚未验证：** 可运行最小 import 闭包、精简后的依赖集合与体积、模型工具调用/流式行为、Shell 取消实效、文件边界、并行子任务清理、记忆并发读写、Skills 脚本路径、聊天断连/停止/重试。未运行依赖安装、测试、服务或真实 API，不声称这些已经可用。
- **统计限制：** 静态导入路径说明必须处理的耦合，不代表每个被导入系统都会立即启动；已统计完整上游文件与直接依赖，未给精简版行数/文件数承诺。

本轮足以支持的范围判断是：五项必要能力可以保留，独立后台子 Agent、MCP、自动发现市场、Dream/Git 维护和完整 WebUI/进程托管可以不成为首版前提；实现时仍需处理跨文件依赖，不能把“功能开关关闭”当作裁剪完成。

## 固定提交来源

以下链接均固定到本次完整 checkout 的 SHA；旧缓存的历史判断仅在版本段单独说明。

[tree]: https://github.com/HKUDS/nanobot/tree/78ab928bdd6090d7dd338c4cbee16cd5780d9663
[project]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/pyproject.toml
[architecture]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/docs/architecture.md
[runner]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/runner.py
[loop]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/loop.py
[context]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/context.py
[registry]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/registry.py
[loader]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/loader.py
[tool-base]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/base.py
[json-schema]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/json_schema.py
[execution]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/execution.py
[tool-search]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/tool_search.py
[provider]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/providers/base.py
[openai-provider]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/providers/openai_compat_provider.py
[filesystem]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/filesystem.py
[shell]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/shell.py
[subagent]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/subagent.py
[subagent-tool]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/subagent.py
[skills]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/skills.py
[memory]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/memory.py
[mcp]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/mcp.py
[web]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/agent/tools/web.py
[gateway-runtime]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/gateway/runtime.py
[gateway-service]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/gateway/service.py
[websocket]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/channels/websocket/runtime.py
[inbound]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/webui/inbound_commands.py
[gateway-services]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/nanobot/webui/gateway_services.py
[ws-docs]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/docs/websocket.md
[upstream-agents]: https://github.com/HKUDS/nanobot/blob/78ab928bdd6090d7dd338c4cbee16cd5780d9663/AGENTS.md
