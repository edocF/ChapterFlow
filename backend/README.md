# ChapterFlow Backend

ChapterFlow 的独立 Python 后端。前端位于仓库根目录的 `frontend/`，二者通过 `contracts/` 中的协议通信。

## 代码结构

```text
src/chapterflow/
├── main.py                # FastAPI 装配入口，当前提供健康检查
├── config.py              # 环境配置
├── api/schemas/           # HTTP Request 和 Response，按业务命名文件
├── domain/                # 学习状态、证据、路线图与规划结果
└── db/
    ├── base.py            # ORM 基类与产品 Schema 名
    ├── session.py         # 异步连接与 Session 工厂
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

目前已完成工程基础、共享输入协议、领域模型与产品数据持久化。学习任务 API、Graph、ChapterWriter 和 checkpoint 装配仍待实现；未来分别放在 `api/routes`、`agents/core_loop`、`agents/chapter_writer` 与 `db/checkpoint.py`，有实际代码时再创建。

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

```powershell
.\.conda\python.exe -m uvicorn chapterflow.main:create_app --factory --reload
```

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

`GET /health` 只表示 HTTP 进程存活，不检查 PostgreSQL、模型或外部搜索服务。
