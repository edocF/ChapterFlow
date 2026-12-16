# 本地 OpenSandbox

固定 server / execd / egress / Python SDK 为 **1.2.1**；Docker Desktop 使用 Linux 容器。

在项目根目录运行：

```powershell
.\deploy\opensandbox\start.ps1
```

脚本构建普通用户工作镜像 `nanobot-sandbox:lesson6-v1`，准备官方镜像，生成随机管理密钥，启动服务并等待健康检查。已有挂载配置匹配的服务只启动；旧服务需显式 -Recreate 更新。密钥留在已忽略的 `config.local.toml`，Agent 自动读取，不需要每次设置环境变量。

## 现在部署了什么

- `opensandbox-server`：管理服务，重启策略 `unless-stopped`，API `http://127.0.0.1:8090`。
- 工作容器：首次调用执行工具时创建，一个会话一份，默认 1 CPU / 512 MiB / 256 进程，执行身份 UID 1000。
- 网络 sidecar：每份工作环境配一个，执行默认禁网的 `dns+nft` 规则。会在 Docker Desktop 中一起出现。
- 通用会话工作文件位于容器 `/workspace`。Livingbook 会话把当前书本目录整体读写挂载到 /workspace，里面只有 goal.md、roadmap.md、notes/、work/；源码、密钥、私人批注、checkpoint 和 Docker socket 不挂入工作沙箱。
- 所有会话将选中的 Skill 及其支持文件只读挂载到 `/skills/<name>/`，将长期记忆目录只读挂载到 `/memory/`；统一通过 `read_file` / `list_dir` 读取。用户 Skill 覆盖同名内置 Skill，脚本可用 `exec` 从挂载路径运行，输出放 `/workspace` 或 `/tmp`。

最终书和正式章节由客户端数据库保存，不在书稿内创建 published 归档。manifest、历史和私人批注位于 .chapterflow/state/<book_id>，不挂载。

普通退出保留工作环境，默认活跃续期 1 小时；到期回收或显式重置只删除沙箱临时文件，挂载的书稿保留。管理服务与 Agent checkpoint 各自使用 SQLite，分别保存生命周期与执行状态。

最初部署的独立演示沙箱保留，不被新 Agent 复用；旧 `check.py` 仅供复查原始接口，不代表本课的普通用户或网络边界。新验收请在 `ChapterFlow` 项目根目录运行：

```powershell
.\chapterflow.cmd check 6 --live
.\chapterflow.cmd sandbox-state -s "lesson6:a"
.\chapterflow.cmd sandbox-reset -s "lesson6:a"
```

`--live` 不调用模型，会临时创建并清理测试容器和测试 checkpoint；白名单测试访问 `example.com`，需要该公开站点可达。reset 会删除指定会话的工作文件，保留对话。

## 管理服务启动

使用上面的 start.ps1，它同时配置存储根白名单和数据 bind mount。旧的简化 docker run 命令缺少书本挂载，不能用于这一版本。已有旧管理服务通过 `start.ps1 -Recreate` 更新，管理状态 named volume 与书稿保留。

健康检查：`http://127.0.0.1:8090/health`。这是 API，不是图形管理平台。Docker Desktop 可看容器、日志和资源，Agent 命令负责按会话查询与重置。

## 当前边界与排错

- `config.local.toml` 使用 `[egress] mode="dns+nft"`；只支持 DNS 过滤的环境会被 Agent 拒绝。
- `host_ip="host.docker.internal"` 供容器内控制面检查宿主发布端口；`publish_host="127.0.0.1"` 仍限制发布范围。SDK 经带认证的服务代理访问执行接口。
- 随机发布端口范围为 `20000–30000`，避开本机曾拒绝绑定的 Windows 高端口范围。端口仍可能被其他程序占用，创建失败会明确报错。检查 `docker logs opensandbox-server`，不要盲目重复创建。
- 网络白名单使用 `CHAPTERFLOW_SANDBOX__ALLOWED_HOSTS`；本机 fake-IP 兼容使用 `CHAPTERFLOW_SANDBOX__PROXY_FAKE_IP`。默认不允许任何公网域名。
- 工作容器是 Docker 隔离，共享内核。管理服务持有 Docker socket，应只在可信本机使用。

依据：[官方 Docker 配置](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.2.1/server/opensandbox_server/examples/example.config.toml)、[官方镜像清单](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.2.1/docs/releases/1.2.1.yaml)、[Python SDK 生命周期](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.2.1/docs/sdks/python.md)。

## Livingbook 持久挂载

默认存储是项目 `.chapterflow/`。`start.ps1` 将它以 Docker 宿主同路径挂入管理服务，同时只读挂入内置 Skill 根、harness 的 skills/ 和 memory/。允许路径仅开放这四个根，不开放整个用户目录或 harness workspace；Python 创建工作沙箱时只选当前书本书稿、各个有效 Skill 目录和 Memory 目录。

已有旧管理容器时，执行 `./deploy/opensandbox/start.ps1 -Recreate` 更新挂载。只替换带本项目标签的管理容器，保留书本目录、已有工作容器和管理状态 named volume。

自定义存储需同时指定 `-StorageRoot`，并配置 `CHAPTERFLOW_STORAGE__ROOT`。Docker 宿主路径与本机不同则同时传 `-HostStorageRoot` 和配置 `CHAPTERFLOW_SANDBOX__HOST_STORAGE_ROOT`。默认 Windows Docker Desktop 映射为 `/run/desktop/mnt/host/<drive>/...`，连接检查会验证实际挂载权限和文件访问；错误时停止，不降级为宿主执行。

Skill/Memory 默认路径由当前 Python 环境和 `load_config().workspace_path` 确定；部署可用 `-WorkspaceRoot`、`-BuiltinSkillsRoot` 显式指定与运行时一致的路径。资料路径需在运行 Docker Desktop 的本地磁盘上；远程 Docker 服务也必须能访问 Python 计算出的同名宿主路径。目录选择或权限变化后，旧会话需 reset 沙箱。

执行 `.\.conda\python.exe -B checks/check_sandbox_resources.py`，用项目内临时资料验证读取、Skill 覆盖、支持脚本、记忆更新、文件工具与 exec 的只读约束；不读取用户记忆正文，结束销毁测试沙箱和临时目录。

服务可用后运行 `.\.conda\python.exe -B checks/check_book_mounts.py`，检查目标与路线可编辑、文件落盘、私有状态不可见和重建后保留。该检查不调用模型。本轮已启动 Docker Desktop 并更新管理服务，真实挂载检查通过；测试书稿保留供 review，测试工作沙箱已销毁。
