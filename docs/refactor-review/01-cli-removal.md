# 01. CLI 移除与纯 HTTP 入口收敛

## 1. 一句话定位与改动背景

这次把命令行入口（`chapterflow` CLI）彻底删干净，只保留「FastAPI 后端 + React 前端」这一条 Web 运行路径。

以前代码同时要兼顾 `typer` 命令行（`chapterflow/cli/commands.py`）、终端富文本进度台（`runtime_console.py`）和一套独立静态 HTML 上下文预览服务（`context_preview.py` + `context_preview.html`）。每改一次 `AgentLoop` 签名或上下文构造，都得额外给 CLI 和它专属的测试擦屁股。删掉之后，整个 `chapterflow` 包只为 HTTP 服务和 Livingbook 领域逻辑服务。

---

## 2. 功能链路串联

删除前后的应用启动路径变化非常简单：

```
【改动前】
  用户终端 (`chapterflow` / `python -m chapterflow`) ─▶ chapterflow/__main__.py ─▶ chapterflow/cli/commands.py
  Web 用户                                          ─▶ uvicorn chapterflow.api.app:create_app --factory

【改动后】
  唯一入口：uvicorn chapterflow.api.app:create_app --factory
  architecture 守卫测试 (tests/architecture/test_package_structure.py) 自动拦截任何残留的 `chapterflow.cli` 导入
```

---

## 3. 核心改动清单与逐一说明

本模块主要是做减法和包边界加固，涉及文件如下：

1. **彻底删除目录与文件**
   - `chapterflow/cli/__init__.py`、`commands.py`、`context_preview.py`、`context_preview.html`、`runtime_console.py`：原 CLI 命令、控制台渲染器和预览小服务器。
   - `chapterflow/__main__.py`：`python -m chapterflow` 入口。
   - `tests/unit/test_book_cli.py`：仅测试 CLI 命令行参数的单元测试。
   - `checks/check_context_preview.py`、`checks/check_fastapi_live.py`、`checks/check_lesson7.py`：依赖 `chapterflow.cli` 的历史手工验收脚本。

2. **`pyproject.toml` 清理**
   - **作用**：去掉仅给 CLI 用的三方包和打包配置。
   - **修改点**：删除 `"typer>=0.9.0"`、`"rich>=13.0.0"`、`[project.scripts]` 中的 `chapterflow = "chapterflow.cli.commands:app"`，以及 `package-data` 里的 `"cli/*.html"`。

3. **`tests/architecture/test_package_structure.py` 加固**
   - **变量 `LEGACY_MODULES`**：把 `"chapterflow.cli"` 加入禁止导入的黑名单集合。
   - **输入/输出/作用**：每次运行架构测试时，`test_legacy_packages_are_no_longer_importable` 和 `test_client_imports_do_not_depend_on_legacy_packages` 会用 `find_spec` 和 AST 扫描全部源码与迁移脚本，确保没有任何角落再出现 `chapterflow.cli`。

4. **`tests/unit/test_agent_identity.py` 改写**
   - **输入**：`AgentLoop` 实例和 `FakeChatModel`。
   - **输出**：通过 `agent.context.build_system_prompt()` 和 `agent.context.prompt_metadata()` 直接校验不同身份提示词模板的隔离性，不再调用已删除的 `chapterflow.cli.context_preview.build_snapshot`。

---

## 4. 编写过程中的小假设与工程决定

1. **决定把 `chapterflow.cli` 直接塞进架构黑名单 `LEGACY_MODULES`**：不只是删目录，而是通过单元测试把「不允许再引 CLI」焊死，防止以后合并代码时意外把 CLI 遗留引用带回来。
2. **决定一并清理依赖 CLI 的旧 `checks/` 脚本（`check_context_preview.py`、`check_fastapi_live.py`、`check_lesson7.py`）**：这 3 个脚本直接 `from chapterflow.cli import ...`，留着只会在导入阶段报错；而与 HTTP/Livingbook 评测相关的 `checks/book_eval/*`、`check_livingbook_loop_live.py`、`eval_livingbook_delivery.py` 已迁至 `make_chat_model` 并完整保留。
3. **没有卸载当前 conda 环境里的 `typer`/`rich` 缓存**：只移除了 `pyproject.toml` 声明，如果你以后重新打包构建镜像，新环境会自动不再安装它们；如果你想顺便清理开发机环境，可执行 `pip uninstall typer rich`。
4. **注意 `tests/unit/livingbook/test_mounts.py` 里有个字符串 `"cli:default"` / `reason="cli"`**：那是测试非 `livingbook:` 普通会话沙箱挂载策略和 404 恢复语义的占位 session key，跟 CLI 包本身无关，因此保留未删（如果介意命名，改天可以统一换成 `"direct:default"`）。
