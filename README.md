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

打开 http://127.0.0.1:8000 即可使用客户端界面；同一进程提供内置 Gateway。开发界面用 `npm --prefix ui run dev`，Vite 会把 `/turns` 转发到本机客户端核心。

`.env` 的 `DATABASE_URL` 是产品数据库地址；核心配置使用 `CHAPTERFLOW_` 前缀，例如 `CHAPTERFLOW_PROVIDERS__DEEPSEEK__API_KEY`、`CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN`、`CHAPTERFLOW_SANDBOX__SERVER_URL`。优先级为进程环境 → 项目 `.env` → `~/.chapterflow/config.json` → 默认值。旧 `AGENTBASE_` 配置不再使用。

真实执行需要模型密钥、PostgreSQL checkpoint 和 OpenSandbox。部署步骤见 [沙箱说明](deploy/opensandbox/README.md)。首次配置数据库后执行：

```powershell
.\chapterflow.cmd checkpoint-setup
.\.conda\python.exe -m alembic upgrade head
```

界面默认离线演示。要连接真实执行，在 `ui/.env.local` 设置 `VITE_AGENT_MODE=live`，然后重新构建或启动界面。缺少模型或 checkpoint 配置时，界面和 `/health/live` 仍可使用，执行接口返回 503。

内置接口包括 `POST /turns`、`GET /turns/{id}`、`GET /turns/{id}/events` 和 `POST /turns/{id}/cancel`。默认同时运行一个父回合；保留最近 32 个进程内回合。checkpoint 持久化会话，浏览器保留本地聊天投影。刷新仅查询和订阅，不重发问题；取消后的重试在同一会话重新执行；未完成失败回合使用 resume。开始响应丢失时先查询已接受回合，无法确认就不自动重发。

正式章节发布、证据与路线自动更新仍待业务接入，见 [产品概述](docs/chapterflow-overview.md)。

## 检查

```powershell
.\.conda\python.exe -m pytest -q
.\.conda\python.exe -m ruff check chapterflow tests migrations
.\.conda\python.exe -m pyright
npm --prefix ui run test:run
npm --prefix ui run build
```

不连接产品数据库时，使用 `pytest -q --ignore=tests/integration/persistence`。核心离线验收可运行 `.\chapterflow.cmd check 4`、`check 5`、`check 7`、`check 8`、`check 9`。
