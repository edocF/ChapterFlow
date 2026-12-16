from pathlib import Path
from xml.etree import ElementTree

import pytest

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.loop import AgentLoop
from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.manager import SandboxManager, SandboxUnavailable
from chapterflow.sandbox.policy import normalize_task_path


def test_skill_catalog_points_to_mounted_override_and_memory(tmp_path, monkeypatch):
    builtin = tmp_path / "builtin"
    workspace = tmp_path / "harness"
    for root, content in [(builtin, "builtin"), (workspace / "skills", "custom")]:
        skill = root / "example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: example\ndescription: {content}\n---\n{content}", encoding="utf-8")
    monkeypatch.setattr("chapterflow.agent.skills.BUILTIN_SKILLS_DIR", builtin)
    builder = ContextBuilder(workspace)
    builder.memory.write_long_term("remember this")
    catalog = ElementTree.fromstring(builder.skills.build_skills_summary())
    location = catalog.findtext("skill/location")
    assert location == "/skills/example/SKILL.md"
    manager = SandboxManager(SandboxConfig(), workspace)
    volumes = {v.mount_path: v for v in manager.volumes("cli:default")}
    selected = volumes[str(Path(location).parent).replace("\\", "/")]
    assert selected.read_only
    assert selected.host.path.endswith("/harness/skills/example")
    assert volumes["/memory"].read_only
    assert "/memory/MEMORY.md" in builder.memory.get_memory_context()
    assert not AgentLoop(None, workspace, sandbox=manager).tools.has("read_context")


@pytest.mark.parametrize("path", ["/skills/example/SKILL.md", "/memory/MEMORY.md", "/skills", "/memory"])
def test_file_reads_accept_resource_paths(path):
    assert normalize_task_path(path, read_only=True) == path
    with pytest.raises(ValueError):
        normalize_task_path(path)


@pytest.mark.parametrize("path", ["/skills/../etc/passwd", "/memory-other/a.md", "/etc/passwd", "context://memory/MEMORY.md"])
def test_read_paths_still_reject_escape_and_host_references(path):
    with pytest.raises(ValueError):
        normalize_task_path(path, read_only=True)


def test_generic_session_mount_change_rejects_old_binding(tmp_path):
    manager = SandboxManager(SandboxConfig(), tmp_path)
    original = manager.metadata("cli:default")
    binding = {"id": "old", "policy_version": manager.version,
               "session_tag": original["nanobot.session"], "mount_version": original["chapterflow.mounts"]}
    skill = tmp_path / "skills" / "new-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("new skill", encoding="utf-8")
    assert manager.metadata("cli:default") != original
    with pytest.raises(SandboxUnavailable, match="mounts changed"):
        manager._client({"configurable": {"thread_id": "cli:default", "sandbox": binding}})


def test_hidden_skill_selected_by_catalog_can_be_mounted(tmp_path, monkeypatch):
    skill = tmp_path / "skills" / ".hidden"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("hidden skill", encoding="utf-8")
    monkeypatch.setattr("chapterflow.agent.skills.BUILTIN_SKILLS_DIR", tmp_path / "builtin")
    builder = ContextBuilder(tmp_path)
    assert ElementTree.fromstring(builder.skills.build_skills_summary()).findtext("skill/location") == "/skills/.hidden/SKILL.md"
    volumes = SandboxManager(SandboxConfig(), tmp_path).volumes("cli:default")
    assert any(v.mount_path == "/skills/.hidden" and v.read_only for v in volumes)
