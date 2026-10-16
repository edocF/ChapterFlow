# ChapterFlow Backend

ChapterFlow 的独立 Python 后端。前端位于仓库根目录的 `frontend/`，二者通过 `contracts/` 中的协议通信。

## 代码结构

```text
src/chapterflow/
├── main.py                # FastAPI 装配入口，当前提供健康检查
├── config.py              # 环境配置
├── api/schemas/           # HTTP Request 和 Response，按业务命名文件
├── domain/                # 学习状态、证据、路线图与规划结果
├── agents/core_loop/      # 学习循环状态和已实现的输入归一化节点
└── db/
    ├── base.py            # ORM 基类与产品 Schema 名
    ├── session.py         # 异步连接与 Session 工厂
    ├── checkpoint.py      # LangGraph checkpoint 独立连接与初始化
    ├── models/            # PostgreSQL Entity，按业务拆分
    └── repositories/      # 持久化操作与对应错误
```

请求模型只放在 `api/schemas`，数据库 Entity 只放在 `db/models`，学习概念与 JSONB 内部结构放在 `domain`。

`LearningRepository` 直接接收现有 Request 或领域模型，直接返回 Entity。状态、证据和路线图分别查询；调用方按需要组装 Agent Context，HTTP 响应按需转换：

```python
from uuid import uuid4

from chapterflow.api.schemas.learning_tasks import LearningTaskResponse

# request 是已通过校验的 StartLearningTaskRequest。
task = await repository.create_task(uuid4(), request)
response = LearningTaskResponse.model_validate(task)
```

目前已完成工程基础、共享输入协议、领域模型、产品数据持久化、checkpoint 装配，以及 Planning 的输入归一化节点。学习任务 API、业务 Graph 连边、学习状态判断、Roadmap 规划和 ChapterWriter 仍待实现。

`normalize_input(state, repository)` 接收现有创建请求、对话消息或事件批次的 JSON 内容，复用 Request 校验并保存原始事实；输出包含 payload、可追溯来源和输入键的归一化结果。它不调用模型，也不生成 Evidence、掌握判断或 Roadmap。

`processed_input_keys` 是 Graph 内部的成功消费记录，以来源类型和原始 ID 组成。归一化只读取这些键，后续节点成功处理后才追加。数据库已经保存但尚未分析的输入仍会返回；已经处理过的事件换一个批次上传也不会重复进入候选输入。该字段由后端 Graph 维护，不属于 HTTP 请求协议。

## 本地环境

项目使用目录内的 Conda 环境，不修改全局环境：

```powershell
conda create --prefix .\.conda python=3.12 pip -y
.\.conda\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

默认开发配置连接用户现有的本地 PostgreSQL 16：`localhost:5432/mydb`。项目不会自行创建或删除该容器。

## 产品数据库迁移

迁移只管理 `chapterflow` Schema，LangGraph checkpoint 表不包含在这里：

```powershell
$env:DATABASE_URL="postgresql+psycopg://postgres:123456@localhost:5432/mydb"
.\.conda\python.exe -m alembic upgrade head
.\.conda\python.exe -m alembic current
```

集成测试默认连接上述本地数据库，也可以通过 `CHAPTERFLOW_TEST_DATABASE_URL` 指向独立测试库。测试只执行向前迁移，不会自动回退或删除现有 Schema。

## 启动

启动时 FastAPI lifespan 使用 `CHECKPOINT_DATABASE_URL` 建立独立的 Psycopg 连接，并由 `AsyncPostgresSaver.setup()` 初始化 checkpoint 表；关闭时释放连接。默认使用 `chapterflow_checkpoints` Schema，可通过 `CHECKPOINT_SCHEMA` 调整；不能使用产品 `chapterflow`、`public` 或系统 Schema。

checkpoint 表不进入 SQLAlchemy 产品 metadata，Alembic 仅管理 `chapterflow` Schema。应用启动完成后，后续 Graph 可以使用 `app.state.checkpointer`；统一以 `str(task_id)` 作为 `configurable.thread_id`，每次执行的 `run_id` 可以变化。

PostgreSQL 必须可用，checkpoint 初始化失败会阻止应用启动。`GET /health` 请求本身仍只表示进程存活，不会访问数据库。

```powershell
.\.conda\python.exe -m uvicorn chapterflow.main:create_app --factory --reload
```

Windows 开发沿用上述 `--reload` 启动方式：当前 Uvicorn 会选择兼容 Psycopg 异步连接的 Selector 事件循环。自定义异步启动入口也必须使用 Selector；Linux 无需此调整。

## 检查

```powershell
# test
.\.conda\python.exe -m pytest -q

# lint
.\.conda\python.exe -m ruff check src tests migrations

# typecheck
.\.conda\python.exe -m pyright src

# migration drift（先设置上方 DATABASE_URL）
.\.conda\python.exe -m alembic check

# dependency consistency
.\.conda\python.exe -m pip check
```

checkpoint 集成测试使用随机命名的独立 Schema，结束时只清理本次测试创建的 Schema，不删除产品数据。
