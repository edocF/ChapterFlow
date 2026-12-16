"""OpenSandbox SDK 适配；控制面凭据不进入工具参数或工作沙箱。"""

import json
import tomllib
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from opensandbox import Sandbox
from opensandbox import SandboxManager as SDKManager
from opensandbox.config import ConnectionConfig
from opensandbox.models.sandboxes import NetworkPolicy, NetworkRule, SandboxFilter

from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.policy import PRIVATE_NETWORKS, validate_allowed_hosts


class OpenSandboxGateway:
    def __init__(self, settings: SandboxConfig):
        self.settings = settings
        self._manager = None
        self._connection = None

    @property
    def connection(self):
        if self._connection is None:
            key = self.settings.api_key.get_secret_value()
            if not key and self.settings.credential_file.is_file():
                data = tomllib.loads(self.settings.credential_file.read_text(encoding="utf-8"))
                key = data.get("server", {}).get("api_key", "")
            if not key:
                raise ValueError(
                    "Configure OpenSandbox API credentials before using execution tools"
                )
            url = urlsplit(self.settings.server_url)
            if (
                url.scheme not in ("http", "https")
                or not url.netloc
                or url.username
                or url.path not in ("", "/")
            ):
                raise ValueError(
                    "OpenSandbox server_url must be an HTTP/HTTPS origin without credentials"
                )
            self._connection = ConnectionConfig(
                domain=url.netloc,
                protocol=url.scheme,
                api_key=key,
                use_server_proxy=True,
                request_timeout=timedelta(seconds=self.settings.ready_timeout),
            )
        return self._connection

    async def _get_manager(self):
        if self._manager is None:
            self._manager = await SDKManager.create(connection_config=self.connection)
        return self._manager

    def network_policy(self):
        # 兼容可信宿主代理的 fake-IP：不整段允许，只由已批准域名的 DNS 响应学习精确地址。
        blocked = [
            network
            for network in PRIVATE_NETWORKS
            if network != "198.18.0.0/15" or not self.settings.proxy_fake_ip
        ]
        rules = [NetworkRule(action="deny", target=network) for network in blocked]
        rules += [
            NetworkRule(action="allow", target=host)
            for host in validate_allowed_hosts(self.settings.allowed_hosts)
        ]
        return NetworkPolicy(defaultAction="deny", egress=rules)

    async def find(self, metadata):
        manager = await self._get_manager()
        matches = []
        for page in range(1, 101):
            result = await manager.list_sandbox_infos(
                SandboxFilter(metadata=metadata, page=page, page_size=100)
            )
            matches.extend(result.sandbox_infos)
            if len(result.sandbox_infos) < 100:
                return matches
        raise RuntimeError("Too many session sandboxes; inspect and clean up before continuing")

    async def create(self, **kwargs):
        return await Sandbox.create(
            self.settings.image,
            metadata=kwargs["metadata"],
            timeout=timedelta(seconds=self.settings.lease_seconds),
            ready_timeout=timedelta(seconds=self.settings.ready_timeout),
            resource={"cpu": self.settings.cpu, "memory": self.settings.memory},
            network_policy=self.network_policy(),
            connection_config=self.connection,
            volumes=kwargs.get("volumes"),
        )

    async def connect(self, sandbox_id):
        return await Sandbox.connect(
            sandbox_id,
            connection_config=self.connection,
            connect_timeout=timedelta(seconds=self.settings.ready_timeout),
        )

    async def info(self, sandbox_id):
        return await (await self._get_manager()).get_sandbox_info(sandbox_id)

    async def kill(self, sandbox_id):
        await (await self._get_manager()).kill_sandbox(sandbox_id)

    async def verify(self, client):
        # 验证实际身份与执行器，而不是仅信任容器标签。
        result = await client.commands.run(
            [
                "/usr/local/bin/python",
                "-I",
                "-c",
                "import json,os; print(json.dumps({'uid':os.geteuid(),'system_writable':os.access('/etc/passwd',os.W_OK)}))",
            ]
        )
        if result.error is not None:
            raise RuntimeError("Sandbox identity probe failed")
        identity = json.loads("".join(item.text for item in result.logs.stdout))
        if identity != {"uid": 1000, "system_writable": False}:
            raise RuntimeError("Sandbox must run as UID 1000 without system write permissions")
        actual = await client.get_egress_policy()
        if actual.model_dump() != self.network_policy().model_dump():
            raise RuntimeError("Sandbox network policy does not match the configured policy")
        endpoint = await client.get_endpoint(18080)
        url = endpoint.endpoint
        if not url.startswith(("http://", "https://")):
            url = self.connection.protocol + "://" + url
        headers = {"OPEN-SANDBOX-API-KEY": self.connection.api_key, **(endpoint.headers or {})}
        async with httpx.AsyncClient(trust_env=False, timeout=10) as http:
            response = await http.get(url.rstrip("/") + "/policy", headers=headers)
            response.raise_for_status()
            status = response.json()
        if status.get("enforcementMode") != "dns+nft":
            raise RuntimeError("Packet-level dns+nft egress enforcement is required")

    async def verify_mounts(self, client, volumes):
        """验证实际挂载权限和普通用户的工作区访问能力。"""
        script = r"""
import json, os, pathlib, re, sys, tempfile
def mount_path(value):
    return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match.group(1), 8)), value)
mounts = {mount_path(p[4]): p[5].split(',') for p in (line.split() for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines())}
expected = json.loads(sys.argv[1])
for path, readonly in expected:
    if path not in mounts or ('ro' in mounts[path]) != readonly:
        raise RuntimeError('Sandbox mount permissions do not match configuration: ' + path)
    os.listdir(path)
    if path.startswith('/skills/'):
        pathlib.Path(path, 'SKILL.md').read_text(encoding='utf-8')
    if readonly:
        try:
            with tempfile.TemporaryFile(dir=path): pass
        except OSError as error:
            if error.errno not in (13, 30): raise
        else:
            raise RuntimeError('Resource mount is writable: ' + path)
if ['/workspace', False] in expected:
    if not all(pathlib.Path('/workspace', name).is_file() for name in ['goal.md', 'roadmap.md']):
        raise RuntimeError('Book mount is missing its goal or roadmap')
    if any(pathlib.Path('/workspace', name).exists() for name in ['.state', '.history', 'annotations', '.book-id', 'context', 'author', 'published']):
        raise RuntimeError('Private state or legacy directories are exposed in the book mount')
    for path in ['/workspace/notes', '/workspace/work']:
        with tempfile.TemporaryFile(dir=path) as stream:
            stream.write(b'mount-check')
print('sandbox-mounts-ok')
"""
        expected = json.dumps([(v.mount_path, v.read_only) for v in volumes])
        result = await client.commands.run(["/usr/local/bin/python", "-I", "-c", script, expected])
        if result.error is not None or "sandbox-mounts-ok" not in "".join(m.text for m in result.logs.stdout):
            raise RuntimeError("Sandbox mount verification failed; inspect Docker host path mapping")

    async def close(self):
        if self._manager is not None:
            await self._manager.close()
