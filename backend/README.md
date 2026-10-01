# ChapterFlow Backend

ChapterFlow 的独立 Python 后端。前端位于仓库根目录的 `frontend/`，二者通过 `contracts/` 中的协议通信。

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
.\.conda\python.exe -m ruff check src tests

# typecheck
.\.conda\python.exe -m pyright src
```

`GET /health` 只表示 HTTP 进程存活，不检查 PostgreSQL、模型或外部搜索服务。
