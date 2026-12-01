# ChapterFlow 本地客户端底座

最新要求：这是一个客户端项目；将 AgentBase 源码直接合并到根目录 chapterflow 包，不保留前后端目录划分、独立 AgentBase 包、upstream 或 THIRD_PARTY 目录。

根目录 chapterflow/ 拥有 Agent、Runtime、内置 Gateway、工具、配置、沙箱、会话、提示词以及原有学习领域和产品存储。界面位于 ui/，由同一客户端进程提供构建产物。tests/、checks/、migrations/、deploy/、pyproject.toml 和 .env 位于项目根目录。

所有 Python 导入统一为 chapterflow.*，移除外部 AgentBase Git 依赖；依赖直接合并到根 pyproject.toml。配置统一使用 CHAPTERFLOW_、项目 .env 与 ~/.chapterflow/config.json。Windows 入口 chapterflow.cmd 使用根目录 .conda。

保留 HTTP/SSE、取消、显式恢复和现有阅读交互。保留产品数据；不迁移或删除已有数据库。原始 MIT 许可保存在普通 LICENSE 文件中。

验收：原有业务和界面测试、迁入核心的离线检查通过；安装包包含提示词、Skills 和预览页面；不依赖任何 agentbase 包或被删除路径。客户端核心同时提供界面和 Gateway。
