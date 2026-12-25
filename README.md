# ChapterFlow

ChapterFlow 现在是一个**逐章生成高质量中文教程的客户端**。用户给出主题、读者基础、用途和篇幅，系统据此组织目录，生成可连续阅读和跟做的章节。编辑质量参考 Datawhale 的 [Hello-Agents](https://github.com/datawhalechina/hello-agents)、[How-Agentic](https://github.com/datawhalechina/how-agentic) 和 [All-in-RAG](https://github.com/datawhalechina/all-in-rag)。

项目原先以自适应学习为目标。本次调整将产品重心移到教程质量。新章不生成选择题和隐藏测试，正式阅读页不记录作答、信心或掌握程度。续章依据目录、已发布章节的交接内容和用户明确提出的写作要求。

## 使用方式

1. 建书，说明主题、读者基础和想完成的项目或想理解的问题。
2. 在对话中确定教程目录，点击「开始生成第一章」。
3. 阅读已发布章节，可以引用原文提问，也可以在生成下一章前补充写作要求。
4. 到章末点击「生成下一章」。工程类章节延续前文的示例、接口和术语。开放练习、图解和交互按需要加入。

## 安装与启动

需要 Python 3.12、Node.js 和 npm。以下在仓库根目录运行。

```powershell
conda create --prefix .\.conda python=3.12 pip -y
.\.conda\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
npm --prefix ui ci
.\scripts\dev.cmd
```

macOS 或 Linux 可运行 `./scripts/dev.sh`。开发界面默认位于 [localhost:5173](http://127.0.0.1:5173)。前端会代理书本和 Turn/SSE 请求。通过 `CHAPTERFLOW_HOST`、`CHAPTERFLOW_PORT`、`CHAPTERFLOW_UI_PORT` 和 `CHAPTERFLOW_PYTHON` 覆盖启动配置。

在 `.env` 中配置模型密钥和 `CHAPTERFLOW_AGENTS__DEFAULTS__MODEL`。示例配置提供 DeepSeek；其官方密钥也可供网页搜索和抓取复用，必要时可单独设置 `CHAPTERFLOW_TOOLS__WEB__SEARCH__DEEPSEEK_API_KEY`。模型缺失时仍可访问已保存的书库。正式书稿保存在 `.chapterflow/library.sqlite`，执行检查点默认保存在 `.chapterflow/runtime/checkpoints.sqlite`。

也可构建前端后只运行本机 API 服务。

```powershell
npm --prefix ui run build
.\.conda\python.exe -m uvicorn chapterflow.api.app:create_app --factory --host 127.0.0.1 --port 8000
```

## 创作流程

课程主编维护目录与章节方向。研究阶段核对资料，策划阶段组织讲解路径，正文与可选演示分别生成，再编译和审核。可定位的核心事实错误、主例故障和关键渲染问题会触发返修。段落长度、配图数量和版式偏好作为编辑建议。

| 路径 | 职责 |
| --- | --- |
| `chapterflow/authoring/` | 课程目录、章节工作流、编辑审核与发布 |
| `chapterflow/agent/`、`chapterflow/runtime/` | 模型工具调用、执行进度与取消 |
| `chapterflow/api/`、`chapterflow/livingbook/` | 本地 API、书库、章节版本与续写 |
| `ui/` | 书架、阅读、章节生成和对话界面 |
| `contracts/` | 共享章节数据结构 |
| `tests/`、`checks/` | 回归测试与评测入口 |

## 检查

```powershell
.\.conda\python.exe -m pytest -q --ignore=tests/integration/persistence
.\.conda\python.exe -m ruff check chapterflow tests
npm --prefix ui run test:run
npm --prefix ui run build
```

- [现行产品方向](docs/chapterflow-overview.md)
- [教材参考与对标样本](docs/research/2026-12-24-courseware-benchmark.md)
- [教程生成改造计划](docs/superpowers/plans/2026-12-24-tutorial-authoring.md)
- [Harness 上下文与缓存约束](docs/research/2026-12-15-harness-prompt-cache.md)
