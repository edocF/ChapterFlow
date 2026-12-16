from unittest.mock import AsyncMock, patch

from typer.testing import CliRunner

from chapterflow.cli import commands
from chapterflow.config.schema import Config


def test_cli_output_book_reaches_existing_runtime(tmp_path):
    config = Config(storage={"root": str(tmp_path)}, _env_file=None)
    agent = type("Fake", (), {"process_direct": AsyncMock(return_value="saved"), "close": AsyncMock()})()
    with patch("chapterflow.config.loader.load_config", return_value=config), \
         patch.object(commands, "_make_provider", return_value=object()), \
         patch.object(commands, "_make_livingbook_loop", new=AsyncMock(return_value=agent)), \
         patch("chapterflow.tracing.init_langfuse"), patch("chapterflow.tracing.flush_langfuse"):
        result = CliRunner().invoke(commands.app, ["agent", "-s", "livingbook:" + "1" * 32, "-m", "生成", "--output", "book"])
    assert result.exit_code == 0, result.output
    assert agent.process_direct.call_args.kwargs["required_output"] == "book"
    assert "saved" in result.output


def test_cli_resume_cannot_change_output_requirement():
    result = CliRunner().invoke(commands.app, ["agent", "--resume", "--output", "book"])
    assert result.exit_code != 0
    assert "resume" in result.output.lower()
