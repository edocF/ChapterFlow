from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from chapterflow.agent.loop import AgentLoop
from chapterflow.config.schema import SandboxConfig
from chapterflow.livingbook.workspace import create_book
from chapterflow.sandbox.gateway import OpenSandboxGateway
from chapterflow.sandbox.manager import SandboxManager


def test_only_current_book_public_directories_mounted(tmp_path):
    book = create_book(tmp_path, title="异步", goal="理解调度")
    manager = SandboxManager(SandboxConfig(), tmp_path / "workspace", storage_root=tmp_path)
    volumes = manager.volumes(book["session_key"])
    assert (volumes[0].mount_path, volumes[0].read_only) == ("/workspace", False)
    assert all(v.read_only for v in volumes[1:])
    assert book["book_id"] in volumes[0].host.path
    assert all(".state" not in v.host.path and "annotations" not in v.host.path for v in volumes)
    assert all(v.read_only for v in manager.volumes("cli:default"))
    with pytest.raises(FileNotFoundError):
        manager.volumes("livingbook:" + "0" * 32)


def test_mount_root_mapping_changes_session_identity(tmp_path):
    book = create_book(tmp_path, title="异步", goal="理解调度")
    a = SandboxManager(SandboxConfig(host_storage_root="/host/a"), tmp_path, storage_root=tmp_path)
    b = SandboxManager(SandboxConfig(host_storage_root="/host/b"), tmp_path, storage_root=tmp_path)
    assert a.metadata(book["session_key"]) != b.metadata(book["session_key"])
    assert a.volumes(book["session_key"])[0].host.path.startswith("/host/a/books/")


@pytest.mark.asyncio
async def test_gateway_passes_mounts_to_sdk(tmp_path):
    book = create_book(tmp_path, title="异步", goal="理解调度")
    settings = SandboxConfig(api_key="test-only")
    manager = SandboxManager(settings, tmp_path, storage_root=tmp_path)
    gateway = OpenSandboxGateway(settings)
    with patch("chapterflow.sandbox.gateway.Sandbox.create", new_callable=AsyncMock) as create:
        await gateway.create(metadata={"test": "one"}, volumes=manager.volumes(book["session_key"]))
        assert create.call_args.kwargs["volumes"][0].mount_path == "/workspace"
        assert all(v.read_only for v in create.call_args.kwargs["volumes"][1:])


class PureChat:
    def get_default_model(self):
        return "test"

    async def chat(self, **kwargs):
        return AIMessage(content="hello")


@pytest.mark.asyncio
async def test_pure_chat_with_old_sandbox_does_not_reconnect(tmp_path):
    sandbox = SimpleNamespace(prepare=AsyncMock(side_effect=AssertionError("unexpected connection")))
    loop = AgentLoop(PureChat(), tmp_path, sandbox=sandbox, checkpointer=InMemorySaver())
    await loop.graph.aupdate_state(loop._run_config("test"), {"sandbox": {"id": "expired"}}, as_node="finish_limit")
    assert await loop.process_direct("hello", "test") == "hello"
    sandbox.prepare.assert_not_called()


@pytest.mark.asyncio
async def test_prepare_checks_actual_mounts_before_persisting_binding(tmp_path):
    book = create_book(tmp_path, title="异步", goal="理解调度")
    client = SimpleNamespace(id="sandbox-one", renew=AsyncMock(), close=AsyncMock(), destroy=AsyncMock())
    gateway = SimpleNamespace(find=AsyncMock(return_value=[]), verify=AsyncMock(), verify_mounts=AsyncMock())

    async def create(**kwargs):
        client.get_info = AsyncMock(return_value=SimpleNamespace(
            metadata=kwargs["metadata"], status=SimpleNamespace(state="Running")))
        assert kwargs["volumes"][0].mount_path == "/workspace"
        return client

    gateway.create = create
    manager = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path, gateway=gateway)
    binding = await manager.prepare(book["session_key"], None)
    gateway.verify_mounts.assert_awaited_once_with(client, manager.volumes(book["session_key"]))
    assert manager.is_prepared(binding)


@pytest.mark.asyncio
async def test_mount_probe_failure_destroys_new_environment(tmp_path):
    from chapterflow.sandbox.manager import SandboxUnavailable

    book = create_book(tmp_path, title="异步", goal="理解调度")
    manager = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path)
    client = SimpleNamespace(id="bad", renew=AsyncMock(), close=AsyncMock(), destroy=AsyncMock())
    client.get_info = AsyncMock(return_value=SimpleNamespace(
        metadata={**manager.metadata(book["session_key"]), "nanobot.policy": manager.version},
        status=SimpleNamespace(state="Running")))
    manager.gateway = SimpleNamespace(find=AsyncMock(return_value=[]), create=AsyncMock(return_value=client),
        verify=AsyncMock(), verify_mounts=AsyncMock(side_effect=RuntimeError("wrong mount")))
    with pytest.raises(SandboxUnavailable):
        await manager.prepare(book["session_key"], None)
    client.destroy.assert_awaited_once()
    assert not manager.is_prepared({"id": "bad"})


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [True, False])
async def test_expired_book_binding_reopens_same_workspace(tmp_path, cached):
    from opensandbox.exceptions.sandbox import SandboxApiException, SandboxError

    session = create_book(tmp_path, title="续章")["session_key"]
    manager = SandboxManager(SandboxConfig(), tmp_path / "workspace", storage_root=tmp_path)
    labels = manager.metadata(session)
    binding = {"id": "expired", "policy_version": manager.version, "session_tag": labels["nanobot.session"],
               "mount_version": labels["chapterflow.mounts"]}
    gone = SandboxApiException(status_code=404, error=SandboxError("DOCKER::SANDBOX_NOT_FOUND"))
    old = SimpleNamespace(id="expired", get_info=AsyncMock(side_effect=gone), close=AsyncMock())
    if cached:
        manager._clients["expired"] = old
    info = SimpleNamespace(id="new", metadata={**labels, "nanobot.policy": manager.version},
                           status=SimpleNamespace(state="Running"))
    new = SimpleNamespace(id="new", get_info=AsyncMock(return_value=info), renew=AsyncMock())
    manager.gateway = SimpleNamespace(connect=AsyncMock(side_effect=gone), find=AsyncMock(return_value=[]),
                                      create=AsyncMock(return_value=new), verify=AsyncMock(), verify_mounts=AsyncMock())
    if cached:
        restored = await manager.prepare(session, binding)
    else:
        from chapterflow.sandbox.manager import SandboxUnavailable

        manager.gateway.connect.side_effect = [SandboxApiException(status_code=503), gone]
        manager.filesystem = AsyncMock(return_value={"content": "saved goal"})
        provider = PureChat()
        provider.chat = AsyncMock(side_effect=[
            AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": "/workspace/goal.md"}, "id": "r"}]),
            AIMessage(content="continued"),
        ])
        agent = AgentLoop(provider, manager.workspace, sandbox=manager, checkpointer=InMemorySaver())
        await agent.graph.aupdate_state(agent._run_config(session), {"sandbox": binding}, as_node="finish_limit")
        with pytest.raises(SandboxUnavailable):
            await agent.process_direct("读取目标", session)
        assert (await agent.inspect_state(session)).next == ("prepare_sandbox",)
        assert await agent.resume_direct(session) == "continued"
        restored = (await agent.inspect_state(session)).values["sandbox"]
        before, after = [call.kwargs["messages"] for call in provider.chat.await_args_list]
        assert after[:len(before)] == before
        assert after[-1].tool_call_id == "r" and "saved goal" in after[-1].content
        manager.filesystem.assert_awaited_once()
    assert restored == {**binding, "id": "new"}
    assert not manager.is_prepared(binding)
    if cached:
        old.close.assert_awaited_once()
    manager.gateway.find.assert_awaited_once_with(labels)
    manager.gateway.verify.assert_awaited_once_with(new)
    manager.gateway.verify_mounts.assert_awaited_once_with(new, manager.volumes(session))
    new.renew.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["auth", "unknown404", "mount", "policy", "foreign", "cli"])
async def test_missing_sandbox_recovery_is_narrow(tmp_path, reason):
    from opensandbox.exceptions.sandbox import SandboxApiException, SandboxError

    from chapterflow.sandbox.manager import SandboxUnavailable

    session = "cli:direct" if reason == "cli" else create_book(tmp_path, title="续章")["session_key"]
    manager = SandboxManager(SandboxConfig(), tmp_path / "workspace", storage_root=tmp_path)
    labels = manager.metadata(session)
    binding = {"id": "old", "policy_version": manager.version, "session_tag": labels["nanobot.session"],
               "mount_version": labels["chapterflow.mounts"]}
    if reason in {"mount", "policy", "foreign"}:
        binding[{"mount": "mount_version", "policy": "policy_version", "foreign": "session_tag"}[reason]] = "wrong"
    error = SandboxApiException(status_code=403 if reason == "auth" else 404,
                                error=SandboxError("UNKNOWN" if reason == "unknown404" else "DOCKER::SANDBOX_NOT_FOUND"))
    manager.gateway = SimpleNamespace(connect=AsyncMock(side_effect=error), find=AsyncMock(), create=AsyncMock())
    with pytest.raises(SandboxUnavailable):
        await manager.prepare(session, binding)
    manager.gateway.find.assert_not_awaited()
    manager.gateway.create.assert_not_awaited()
