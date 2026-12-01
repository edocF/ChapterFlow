# 本地 OpenSandbox

固定 server / execd / egress / Python SDK 为 **1.2.1**；Docker Desktop 使用 Linux 容器。

在项目根目录运行：

```powershell
.\deploy\opensandbox\start.ps1
```

脚本构建普通用户工作镜像 `nanobot-sandbox:lesson6-v1`，准备官方镜像，生成随机管理密钥，启动服务并等待健康检查。已有服务只启动，不重复创建。密钥留在已忽略的 `config.local.toml`，Agent 自动读取，不需要每次设置环境变量。

## 现在部署了什么

- `opensandbox-server`：管理服务，重启策略 `unless-stopped`，API `http://127.0.0.1:8090`。
- 工作容器：首次调用执行工具时创建，一个会话一份，默认 1 CPU / 512 MiB / 256 进程，执行身份 UID 1000。
- 网络 sidecar：每份工作环境配一个，执行默认禁网的 `dns+nft` 规则。会在 Docker Desktop 中一起出现。
- 工作文件位于容器 `/workspace`，没有宿主源码、配置或 Docker socket 挂载。

普通退出保留工作环境，默认活跃续期 1 小时；到期回收或显式重置会删除文件。管理服务的 SQLite 保存生命周期数据，Agent 的 PostgreSQL 保存会话与环境绑定，两者职责不同。

最初部署的独立演示沙箱保留，不被新 Agent 复用；旧 `check.py` 仅供复查原始接口，不代表本课的普通用户或网络边界。新验收请在 `ChapterFlow` 项目根目录运行：

```powershell
.\chapterflow.cmd check 6 --live
.\chapterflow.cmd sandbox-state -s "lesson6:a"
.\chapterflow.cmd sandbox-reset -s "lesson6:a"
```

`--live` 不调用模型，会临时创建并清理测试容器和测试 checkpoint；白名单测试访问 `example.com`，需要该公开站点可达。reset 会删除指定会话的工作文件，保留对话。

## 等价的管理服务启动命令

先用脚本准备镜像与本地配置；已有同名服务用 `docker start opensandbox-server`。

```powershell
$sandboxConfig = (Resolve-Path .\deploy\opensandbox\config.local.toml).Path
docker run -d --name opensandbox-server --restart unless-stopped `
  --label nanobot.component=opensandbox-server `
  --network bridge --cpus 1 --memory 512m --pids-limit 256 `
  -p 127.0.0.1:8090:8090 `
  --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock `
  --mount "type=bind,source=$sandboxConfig,target=/etc/opensandbox/config.toml,readonly" `
  --mount type=volume,source=nanobot-opensandbox-data,target=/root/.opensandbox `
  sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/server:release-1.2.1
```

健康检查：`http://127.0.0.1:8090/health`。这是 API，不是图形管理平台。Docker Desktop 可看容器、日志和资源，Agent 命令负责按会话查询与重置。

## 当前边界与排错

- `config.local.toml` 使用 `[egress] mode="dns+nft"`；只支持 DNS 过滤的环境会被 Agent 拒绝。
- `host_ip="host.docker.internal"` 供容器内控制面检查宿主发布端口；`publish_host="127.0.0.1"` 仍限制发布范围。SDK 经带认证的服务代理访问执行接口。
- 随机发布端口范围为 `20000–30000`，避开本机曾拒绝绑定的 Windows 高端口范围。端口仍可能被其他程序占用，创建失败会明确报错。检查 `docker logs opensandbox-server`，不要盲目重复创建。
- 网络白名单和本机 fake-IP 兼容选项见[第 6 课](../../lessons/06-shell-and-web.md)。默认不允许任何公网域名。
- 工作容器是 Docker 隔离，共享内核。管理服务持有 Docker socket，应只在可信本机使用。

依据：[官方 Docker 配置](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.2.1/server/opensandbox_server/examples/example.config.toml)、[官方镜像清单](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.2.1/docs/releases/1.2.1.yaml)、[Python SDK 生命周期](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.2.1/docs/sdks/python.md)。
