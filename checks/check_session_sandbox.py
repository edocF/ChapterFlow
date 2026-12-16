"""会话沙箱验收：默认只用模拟后端，不访问模型或 Docker。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from opensandbox.models.execd import OutputMessage

from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.manager import SandboxManager, SandboxUnavailable
from chapterflow.sandbox.gateway import OpenSandboxGateway
from chapterflow.sandbox.policy import normalize_task_path, validate_allowed_hosts


class FakeClient:
    def __init__(self, sandbox_id, metadata):
        self.id = sandbox_id
        self.info = SimpleNamespace(id=sandbox_id, metadata=metadata, status=SimpleNamespace(state="Running"))
        self.renewed = 0
        self.closed = False
        self.destroyed = False

    async def get_info(self):
        if self.destroyed:
            raise SandboxUnavailable("Sandbox no longer exists; reset explicitly")
        return self.info

    async def renew(self, timeout):
        self.renewed += 1

    async def close(self):
        self.closed = True

    async def destroy(self):
        self.destroyed = True


class FakeGateway:
    def __init__(self):
        self.clients = {}
        self.creates = 0

    async def find(self, metadata):
        return [client.info for client in self.clients.values()
                if all(client.info.metadata.get(k) == v for k, v in metadata.items()) and not client.destroyed]

    async def create(self, **kwargs):
        self.creates += 1
        client = FakeClient(f"fake-{self.creates}", kwargs["metadata"])
        self.clients[client.id] = client
        return client

    async def connect(self, sandbox_id):
        if sandbox_id not in self.clients or self.clients[sandbox_id].destroyed:
            raise SandboxUnavailable("Sandbox no longer exists; reset explicitly")
        return self.clients[sandbox_id]

    async def close(self):
        pass

    async def verify(self, client):
        pass

    async def verify_mounts(self, client, volumes):
        pass

    async def info(self, sandbox_id):
        return await self.clients[sandbox_id].get_info()

    async def kill(self, sandbox_id):
        self.clients[sandbox_id].destroyed = True


class SessionChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.gateway = FakeGateway()
        self.manager = SandboxManager(SandboxConfig(), Path(self.temp.name), gateway=self.gateway)

    async def test_same_session_reconnects_and_other_session_isolated(self):
        first = await self.manager.prepare("chat:a", None)
        again = await self.manager.prepare("chat:a", first)
        second = await self.manager.prepare("chat:b", None)
        self.assertEqual(first, again)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.gateway.creates, 2)
        self.assertGreater(self.gateway.clients[first["id"]].renewed, 0)

    async def test_missing_or_foreign_binding_does_not_create_replacement(self):
        binding = await self.manager.prepare("chat:a", None)
        with self.assertRaises(SandboxUnavailable):
            await self.manager.prepare("chat:b", binding)
        self.gateway.clients[binding["id"]].destroyed = True
        with self.assertRaises(SandboxUnavailable):
            await self.manager.prepare("chat:a", binding)
        self.assertEqual(self.gateway.creates, 1)

    async def test_crash_between_create_and_checkpoint_reuses_labelled_instance(self):
        first = await self.manager.prepare("chat:a", None)
        recovered = await self.manager.prepare("chat:a", None)
        self.assertEqual(first, recovered)
        self.assertEqual(self.gateway.creates, 1)

    async def test_close_retains_remote_resource(self):
        binding = await self.manager.prepare("chat:a", None)
        await self.manager.close()
        client = self.gateway.clients[binding["id"]]
        self.assertTrue(client.closed)
        self.assertFalse(client.destroyed)

    async def test_sdk_manager_factory_is_awaited(self):
        sdk = SimpleNamespace(list_sandbox_infos=AsyncMock(return_value=SimpleNamespace(sandbox_infos=[])),
                              close=AsyncMock())
        settings = SandboxConfig(api_key="test-key")
        with patch("chapterflow.sandbox.gateway.SDKManager.create", new=AsyncMock(return_value=sdk)) as factory:
            gateway = OpenSandboxGateway(settings)
            self.assertEqual(await gateway.find({"session": "test"}), [])
            await gateway.close()
            factory.assert_awaited_once()
            sdk.close.assert_awaited_once()

    async def test_streamed_command_output_is_bounded_before_sdk_accumulation(self):
        binding = await self.manager.prepare('chat:a', None)
        async def run(command, **kwargs):
            self.assertTrue(kwargs['handlers'].skip_accumulation)
            await kwargs['handlers'].on_stdout(OutputMessage(text='x'*2000,timestamp=0))
            return SimpleNamespace(exit_code=0,error=None,logs=SimpleNamespace(stdout=[],stderr=[]))
        self.gateway.clients[binding['id']].commands=SimpleNamespace(run=run)
        result=await self.manager.run({'configurable':{'thread_id':'chat:a','sandbox':binding}}, 'print lots',output_limit=300)
        self.assertEqual(sum(len(item.text) for item in result.logs.stdout),300)
        self.assertIn('truncated',result.logs.stderr[0].text)

    async def test_broken_command_stream_interrupts_remote_execution(self):
        binding = await self.manager.prepare('chat:a', None)
        async def run(command, **kwargs):
            await kwargs['handlers'].on_init('running-command')
            raise ConnectionError('stream disconnected')
        interrupt = AsyncMock()
        self.gateway.clients[binding['id']].commands = SimpleNamespace(run=run, interrupt=interrupt)
        with self.assertRaises(ConnectionError):
            await self.manager.run({'configurable':{'thread_id':'chat:a','sandbox':binding}}, 'long work')
        interrupt.assert_awaited_once_with('running-command')

    def test_fake_ip_compatibility_does_not_allow_a_whole_network(self):
        strict = OpenSandboxGateway(SandboxConfig(api_key='test'))
        compatible = OpenSandboxGateway(SandboxConfig(api_key='test', proxy_fake_ip=True, allowed_hosts=['example.com']))
        self.assertNotEqual(strict.settings.proxy_fake_ip, compatible.settings.proxy_fake_ip)
        policy = compatible.network_policy()
        self.assertEqual(policy.default_action, 'deny')
        self.assertEqual([r.target for r in policy.egress if r.action == 'allow'], ['example.com'])
        self.assertIn('10.0.0.0/8', [r.target for r in policy.egress if r.action == 'deny'])

    def test_task_paths_reject_host_and_escape(self):
        self.assertEqual(normalize_task_path("notes.txt"), "/workspace/notes.txt")
        self.assertEqual(normalize_task_path("/workspace/data/a.txt"), "/workspace/data/a.txt")
        for path in ("../secret", "/etc/passwd", "D:\\project\\secret", "\\\\server\\share", "~/.ssh/id", "/workspace/../etc", "/workspace\\..\\etc"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                normalize_task_path(path)

    def test_allowlist_accepts_exact_domains_and_rejects_local_targets(self):
        self.assertEqual(validate_allowed_hosts(["example.com"]), ["example.com"])
        for host in ("localhost", "127.0.0.1", "169.254.169.254", "*.com", "::1", "host.docker.internal", "example.com/path"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                validate_allowed_hosts([host])


if __name__ == "__main__":
    unittest.main(verbosity=2)
