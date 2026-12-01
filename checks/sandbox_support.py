"""供离线图检查使用的沙箱替身；生产代码不包含本机回退。"""

from check_session_sandbox import FakeGateway
from check_sandbox_tools import ToolBackend
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.config.schema import SandboxConfig


class OfflineSandboxManager(SandboxManager):
    def __init__(self, workspace, gateway=None):
        super().__init__(SandboxConfig(), workspace, gateway=gateway or FakeGateway())

    async def filesystem(self, config, operation, **arguments):
        client = self._client(config)
        if not hasattr(client, 'backend'):
            client.backend = ToolBackend()
            client.backend.files['/workspace/note.txt'] = 'lesson4-check'
        return await client.backend.filesystem(config, operation, **arguments)

    async def run(self, config, command, working_dir=None, **kwargs):
        self._client(config)
        return await ToolBackend().run(config, command, working_dir, **kwargs)
