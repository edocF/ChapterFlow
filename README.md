# ChapterFlow

ChapterFlow 是逐章生成、自适应调整的交互式学习客户端。界面、Agent 执行、工具、会话与产品数据属于同一个项目。

```text
chapterflow/       客户端核心
  agent/           Agent、上下文、Skills、记忆与工具
  runtime/         回合运行、进度事件与取消
  api/             内置本机 Gateway、SSE 与界面文件服务
  config/          配置模型与加载
  providers/       模型连接
  session/         checkpoint 与会话锁
  sandbox/         OpenSandbox 文件与命令执行
  cli/             命令入口与上下文预览
  prompts/         内置提示词
  domain/          学习领域模型
  db/              产品持久化
ui/                阅读界面
contracts/         共享输入结构
migrations/        产品数据库迁移
checks/            核心能力检查脚本
tests/             自动化测试
deploy/            本地沙箱部署
pyproject.toml     项目依赖与打包
chapterflow.cmd    Windows 启动入口
```

AgentBase 的代码已直接合并并改名为 `chapterflow`，不再作为外部包安装。项目不保留独立的 AgentBase、upstream 或 THIRD_PARTY 目录。

## 安装与启动

所有 Python 命令都在项目根目录运行：

```powershell
conda create --prefix .\.conda python=3.12 pip -y
.\.conda\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
npm --prefix ui ci
npm --prefix ui run build
.\chapterflow.cmd gateway
```

打开 http://127.0.0.1:8000 即可使用客户端界面；同一进程提供内置 Gateway。开发界面用 `npm --prefix ui run dev`，Vite 会把 `/books` 和 `/turns` 同源转发到本机客户端核心。

执行配置使用 `CHAPTERFLOW_` 前缀，例如 `CHAPTERFLOW_PROVIDERS__DEEPSEEK__API_KEY`、`CHAPTERFLOW_STORAGE__ROOT`、`CHAPTERFLOW_CHECKPOINT__SQLITE_PATH`。优先级为进程环境 → 项目 `.env` → `~/.chapterflow/config.json` → 默认值。

checkpoint 默认保存到 `.chapterflow/runtime/checkpoints.sqlite`。文件与命令工具使用 OpenSandbox，网页搜索与读取使用下方配置。部署见 [沙箱说明](deploy/opensandbox/README.md)。原 `CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN` 不再使用；旧产品数据库及迁移仅供显式维护，不是本地执行的前置条件。

### 网页搜索、读取与图片搜索

`web_search(kind="web")` 优先使用 DeepSeek Search，复用直连官方的 DeepSeek 模型密钥。它返回短片段、逐页摘要和来源链接。先根据摘要筛选相关 URL，再用 `web_fetch` 阅读原文，核实事实和引文。只有缺少抓取工具时才使用 `include_content=true` 请求可用的正文。搜索词最多 128 个字符。使用模型代理或独立密钥时，可在项目根目录 `.env` 配置 `CHAPTERFLOW_TOOLS__WEB__SEARCH__DEEPSEEK_API_KEY`。配置变更在重启客户端服务后生效。 [DeepSeek 网页搜索与抓取指南](https://api-docs.deepseek.com/zh-cn/guides/search/)

```dotenv
CHAPTERFLOW_PROVIDERS__DEEPSEEK__API_KEY=你的DeepSeek密钥
# CHAPTERFLOW_TOOLS__WEB__SEARCH__DEEPSEEK_API_KEY=单独用于搜索和抓取的官方密钥
CHAPTERFLOW_TOOLS__WEB__SEARCH__OPENVERSE_ENABLED=true
```

`web_fetch` 使用同一 DeepSeek 密钥抓取公共网页。DeepSeek 返回 Markdown 正文，ChapterFlow 在正文中整理标题和定位段落。`open` 读开头，`scroll` 用上次返回的 `start_char` 继续读，`find` 按词查找。每次调用都会请求抓取。未配置 DeepSeek，或遇到超时、404、空正文等可回退情况时，客户端直接读取公网 HTTP/HTTPS 页面，无需配置域名白名单。仅允许 80/443 端口，每次重定向重新校验并固定公网 IP。检测到代理合成的 198.18.0.0/15 地址时，通过 Google DNS over HTTPS 查询该域名的真实公网地址。HTML 和普通文本由模型辅助标注 Markdown 标题和列表，原文由程序保留。已有 Markdown 和代码无需再调用模型。沙箱命令的网络策略不变。

图片工具 `image_search` 使用 Openverse 匿名图库，默认同时检索插图和照片。保留 CC0、Public Domain Mark 和 CC BY 的授权要求。优先用 1～3 个英文词描述可见物体。没有可用候选时最多自动简化重试两次，限流、授权或网络错误不重试。成书时通过 `Image` 组件展示图片，并附上出处和许可。 [Openverse API](https://api.openverse.org/v1/)

仅当主 Agent 的单次搜索或抓取结果超过 6,000 字符时，才会把该次完整工具返回保存到 `work/research/web_search/` 或 `work/research/web_fetch/`，并在模型预览中附上路径。短结果直接返回，不写文件。抓取只保存当次取得的范围或匹配片段。子 Agent 不执行此预览和保存策略。

Livingbook 的 `deep_search` 核对原文摘录后，使用一次独立模型调用综合研究员笔记和证据。默认使用规划模型，可通过 `CHAPTERFLOW_TOOLS__RESEARCH__REPORT_MODEL` 指定报告模型。综合阶段共享原有研究超时预算。

- 主 Agent 收到综合摘要、局限、报告目录和证据行号，回执上限为 4,000 字符。
- `work/research/deep_search/<hash>/report.md` 保存完整报告，`evidence.json` 保存原始证据包。报告的 `[F1]` 指向第 1 条发现，文末列出对应来源。编号校验不能保证推论正确，引用前仍需检查原文和适用条件。
- `work/research/index.json` 同时保留新旧记录。若没有可核验发现，则跳过写作。若综合超时、引用无效或报告写入失败，则返回证据概览。独立研究 CLI 和 HTTP API 保持原有证据包接口。

例如可对 Livingbook 说“搜索事件循环的官方资料和示意图，引用实际读到的来源，用合适的图片补充第一章”。如需真实场景照片，可以说“从图库找一张照片”。

```powershell
.\chapterflow.cmd checkpoint-setup
.\.conda\python.exe -B checks/check_local_checkpoint.py
```

界面默认打开真实书架。建书后先与 Livingbook 聊天，明确点击“生成书本”才请求正式书；也可从“体验演示”进入原有演示。真实书本不需要 `VITE_AGENT_MODE`；该选项仅控制演示里的旧陪读通道。缺少模型配置时仍能建书、读章和保存作答/反馈，执行接口返回 503。

内置接口包括 `POST /turns`、`GET /turns/{id}`、`GET /turns/{id}/events` 和 `POST /turns/{id}/cancel`。默认同时运行一个父回合，保留最近 32 个进程内回合。真实书本消息从 checkpoint 恢复，不把浏览器聊天副本作为权威记录。刷新只查询和订阅；未完成工作明确 resume。开始响应丢失时先核对状态，无法确认就保留输入并锁定重复提交，等待用户核对。

Livingbook 已接通本地书稿、沙箱挂载、分文件创作、整书事务保存、书本 HTTP 和真实界面。章末可以查看指定版本的已同步学习记录，明确发起整理反馈或生成下一章。生成下一章保留已有章节的内容和顺序，整本书验证并保存后显示新章。实际验收结果见 [Task 10 验收记录](docs/superpowers/reviews/2026-12-04-livingbook-task10.md)。

Livingbook Agent 的本地 Markdown 书稿、挂载、路线与 Note 组织见 [Livingbook 设计](docs/superpowers/specs/2026-12-01-livingbook-agent-design.md)；当前范围止于 Task 9。

逐项新增/修改文件、接口、测试和实施顺序见 [Livingbook 改造计划](docs/superpowers/plans/2026-12-01-livingbook-local-files.md)。

## 检查

```powershell
.\.conda\python.exe -m pytest -q
.\.conda\python.exe -m ruff check chapterflow tests migrations
.\.conda\python.exe -m pyright
npm --prefix ui run test:run
npm --prefix ui run build
```

不连接产品数据库时，使用 `pytest -q --ignore=tests/integration/persistence`。核心离线验收可运行 `.\chapterflow.cmd check 4`、`check 5`、`check 7`、`check 8`、`check 9`。

Livingbook 当前工作书稿根直接包含 `goal.md`、`roadmap.md`、`notes/`、`work/`，整体读写挂载到沙箱 `/workspace`；manifest、历史和私人批注保存在 `.chapterflow/state/<book_id>/`，数据库不挂入沙箱。目标和路线均可编辑。正式书和章节保存到 `.chapterflow/library.sqlite`，不使用 `published/` 文件归档。

Skill 和长期记忆分别只读挂载到 `/skills/<name>/`、`/memory/`，与书稿统一使用 `read_file` / `list_dir`；不再提供 `read_context` 工具。用户 Skill 覆盖同名内置 Skill，资料保持只读，书稿保持可写。

身份提示词按 Agent 分开：`chapterflow/prompts/livingbook-identity.md` 描述学习书稿职责，`generic-identity.md` 提供通用身份，`agent-instructions.md` 保存共用工具与沙箱规则，均用 XML 组织。当前客户端默认选择 Livingbook；不自动把目标和路线全文加入每次对话，模型通过文件工具按需读取。

Livingbook 的教学细节通过现有 Skill 按需读取：[学习组织与反馈](chapterflow/skills/livingbook/references/learning.md) 说明目标、路线索引和 Note 判断，[章节创作](chapterflow/skills/livingbook/references/authoring.md) 说明分文件格式。自然聊天澄清需求，明确请求即可开始；例子和练习由 Agent 自主选择，反馈依据与推断分开，不设置强制教学阶段。数据库中的反馈尚不会自动进入模型，只处理实际交给 Agent 的观察。

默认身份由 `agents.defaults.identity_prompt`（环境变量 `CHAPTERFLOW_AGENTS__DEFAULTS__IDENTITY_PROMPT`）指定，值是不含 `.md` 的模板名。不同实例可用 `make_agent(config, provider, checkpointer, identity_prompt="generic-identity")` 明确覆盖；新增角色只需增加对应提示词并在创建时选择，不根据会话名切换。上下文预览沿用配置中的选择。共享 workspace 的 `IDENTITY.md` 不再自动加载；其中需要保留的角色内容应移到对应模板。

## 生成可用书本

源文件布局是 `work/book.json`、`work/chapters/<key>/chapter.json`、`components/<element-id>.json` 与 `assessment.json`。现有写/编辑工具检查每个候选文件；生成结束前再验证整本书、分配正式身份/版本并事务保存。没有新增发布工具。源文件示例见 [创作 Skill](chapterflow/skills/livingbook/references/authoring.md)。

通过 `POST /books` 传入 `title`、`goal` 创建书本；随后向 `POST /books/{book_id}/turns` 发送 `message` 聊天，需要生成时加 `required_output: "book"`。服务器派生书本会话，并返回原有 SSE/result/cancel 地址。也可在同一书本会话使用 CLI：

```powershell
.\chapterflow.cmd agent --session "livingbook:<book_id>" --message "根据我们的讨论生成书本" --output book
.\chapterflow.cmd agent --session "livingbook:<book_id>" --resume
```

普通聊天省略 `--output`；`--resume` 保留原交付要求，不能同时传 `--output`。既有 `POST /turns` 接受可选 `required_output: "book"`，原 SSE/result/cancel 协议保持。请求 book 交付时，校验或保存失败不会报告 completed；内容错误在同一执行预算内返回 Agent 修复。

`GET /books/{id}` 读取目标、路线、Note 索引和正式章节目录；`/chapters/{chapter_id}?version=1` 读取指定正式版本，`/messages` 从 checkpoint 恢复可见对话，`/execution` 查询待恢复工作。目标修改使用 `PATCH /books/{id}/goal`，传 `content`、`expected_revision`；运行中须明确传 `cancel_active: true` 才先取消并等待收尾。崩溃遗留 pending 须先恢复完成，不能直接换目标。

`POST /books/{id}/events` 复用 `input_id` 与 `events` 的六类事件格式，作答与反馈保存在 `library.sqlite`；重复提交去重、内容冲突整批回滚，允许提交旧正式版本的答案。`GET /books/{id}/events?after=0&limit=100` 按服务器游标读取。无模型配置时仍可创建/读取书本、读取消息和保存事件，执行返回 503。完整路由见 [Task 6](docs/superpowers/plans/2026-12-02-task6-book-http.md)。

HTTP 主 Agent 支持 `ask_user`：提问后当前执行进入 `waiting` 并释放运行槽；问题与回答保存在原有 SQLite checkpoint。`GET /books/{id}/execution` 返回 `pending_question`；`POST /books/{id}/questions/{request_id}/answer` 接收 `answers`，只保存回答，不调用模型，同答案重试返回 `replayed: true`。界面首次保存后衔接原 resume；刷新不会自动恢复。`POST /books/{id}/questions/{request_id}/cancel` 结束待答任务；编辑目标时可明确 `cancel_active` 先结束。无模型仍可回答，CLI 与子 Agent 不注册该工具。详见 [提问设计](docs/superpowers/specs/2026-12-03-ask-user-tool-design.md)。

真实沙箱验收：`.\.conda\python.exe -B checks/check_book_completion.py`。它使用受控 provider，不调用模型服务；验证分文件写入、校验拒绝、大文件小 patch、预览 CAS、整书事务和提交后的重启去重，结束清理测试沙箱与临时库。
