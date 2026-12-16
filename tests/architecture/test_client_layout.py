import ast
from importlib import resources
from pathlib import Path

import chapterflow
from chapterflow.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_client_core_lives_in_the_root_chapterflow_package():
    assert Path(chapterflow.__file__).resolve().parent == ROOT / "chapterflow"
    for name in ("backend", "frontend", ".upstream", "THIRD_PARTY", "AgentBase"):
        assert not (ROOT / name).exists()
    assert (ROOT / "ui" / "package.json").is_file()


def test_core_does_not_import_or_require_an_external_package():
    for path in (ROOT / "chapterflow").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert all(not alias.name.startswith("agentbase") for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("agentbase")
    assert "git+https" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_client_configuration_and_prompt_assets_are_local():
    from chapterflow.config import Config

    assert Config.model_config["env_prefix"] == "CHAPTERFLOW_"
    assert Settings.__module__ == "chapterflow.config.schema"
    for name in ("generic-identity.md", "livingbook-identity.md", "agent-instructions.md"):
        assert resources.files("chapterflow.prompts").joinpath(name).is_file()
