import pytest
from langchain_core.messages import AIMessage

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.factory import make_agent
from chapterflow.config.schema import Config
from tests.fakes.chat_model import FakeChatModel


@pytest.mark.asyncio
async def test_agent_instances_use_their_selected_identity_and_preview(tmp_path, monkeypatch):
    templates = tmp_path / "prompts"
    templates.mkdir()
    from chapterflow.prompts import TEMPLATES_DIR

    # Keep real shared templates; add a second independent identity.
    for source in TEMPLATES_DIR.glob("*.md"):
        (templates / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (templates / "reviewer-identity.md").write_text("<identity>REVIEWER-ONLY</identity>", encoding="utf-8")
    monkeypatch.setattr("chapterflow.prompts.TEMPLATES_DIR", templates)
    config = Config(agents={"defaults": {"workspace": str(tmp_path / "harness")}}, _env_file=None)
    chat_models = [FakeChatModel(replies=[AIMessage(content="hello")]) for _ in range(2)]
    agents = [
        make_agent(config, chat_models[0], None),
        make_agent(config, chat_models[1], None, identity_prompt="reviewer-identity"),
    ]
    try:
        for index, agent in enumerate(agents):
            await agent.process_direct("hello", f"test:{index}")
            actual = chat_models[index].calls[0]["messages"][0].content
            assert agent.context.build_system_prompt() == actual
            assert "/skills" in actual and "/memory" in actual
            if index == 0:
                assert "Livingbook" in actual
                assert "goal.md" in actual
                assert "REVIEWER-ONLY" not in actual
            else:
                assert "REVIEWER-ONLY" in actual
                assert "goal.md" not in actual
                assert "<livingbook_agent>" not in actual
                assert "prompt:reviewer-identity" in agent.context.build_system_prompt_sections()[0].sources
        # Rebuilding either preview must not report the other agent's prompt versions.
        assert "reviewer-identity" not in agents[0].context.prompt_metadata()["prompt_versions"]
        assert "livingbook-identity" not in agents[1].context.prompt_metadata()["prompt_versions"]
    finally:
        for agent in agents:
            await agent.close()


def test_generic_identity_does_not_include_livingbook_or_shared_workspace_identity(tmp_path):
    (tmp_path / "IDENTITY.md").write_text("LEGACY-SHARED-IDENTITY", encoding="utf-8")
    prompt = ContextBuilder(tmp_path).build_system_prompt()
    assert "goal.md" not in prompt
    assert "<livingbook_agent>" not in prompt
    assert "LEGACY-SHARED-IDENTITY" not in prompt


@pytest.mark.parametrize("name", ["missing-identity", "../identity", "/identity", "identity.md"])
def test_unknown_or_invalid_identity_is_rejected_before_execution(tmp_path, name):
    with pytest.raises(ValueError, match="identity"):
        ContextBuilder(tmp_path, identity_prompt=name)
