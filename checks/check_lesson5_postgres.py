"""Opt-in instructor integration check; uses the DSN environment variable.

Runs two separate Python processes and removes only its own UUID-named thread.
The model-context learner exercise is replaced by a minimal test double.
"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import UUID, uuid4

from langchain_core.messages import SystemMessage

from check_lesson5 import ScriptedProvider
from chapterflow.agent.loop import AgentLoop
from chapterflow.session.checkpoint import open_checkpointer, run_async, setup_checkpoints

PREFIX = "lesson5:teacher-check:"


async def worker(phase: str, thread: str):
    if not thread.startswith(PREFIX):
        raise ValueError("This check only owns its generated test thread")
    UUID(thread.removeprefix(PREFIX))
    dsn = os.environ["CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN"]
    if phase == "--write":
        await setup_checkpoints(dsn)
    async with open_checkpointer(dsn) as saver:
        if phase == "--cleanup":
            await saver.adelete_thread(thread)
            return
        workspace = Path(os.environ["CHAPTERFLOW_TEST_WORKSPACE"])
        agent = AgentLoop(ScriptedProvider(), workspace, checkpointer=saver)
        agent.context.build_model_messages = lambda history: [SystemMessage(content="test prefix"), *history]
        if phase == "--write":
            await agent.process_direct("first marker", thread)
        else:
            snapshot = await agent.inspect_state(thread)
            assert [m.content for m in snapshot.values["messages"]] == ["first marker", "answer"]
            await agent.process_direct("second marker", thread)
            snapshot = await agent.inspect_state(thread)
            assert [m.content for m in snapshot.values["messages"]] == ["first marker", "answer", "second marker", "answer"]
            assert snapshot.values["iterations"] == 1
            assert snapshot.next == ()
            assert all(not isinstance(m, SystemMessage) for m in snapshot.values["messages"])


if __name__ == "__main__":
    if "CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN" not in os.environ:
        raise SystemExit("Set CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN first")
    if len(sys.argv) == 3:
        if sys.argv[1] not in {"--write", "--read", "--cleanup"}:
            raise SystemExit("Unknown worker phase")
        try:
            run_async(worker(sys.argv[1], sys.argv[2]))
        except Exception as exc:
            raise SystemExit(f"PostgreSQL instructor check failed ({type(exc).__name__})")
    else:
        thread = PREFIX + str(uuid4())
        script = str(Path(__file__).resolve())
        project = Path(script).parents[1]
        with tempfile.TemporaryDirectory(prefix=".lesson5-pg-check-", dir=project) as directory:
            workspace = Path(directory).resolve()
            assert workspace.is_relative_to(project) and workspace != project
            os.environ["CHAPTERFLOW_TEST_WORKSPACE"] = str(workspace)
            try:
                subprocess.run([sys.executable, "-B", script, "--write", thread], check=True)
                subprocess.run([sys.executable, "-B", script, "--read", thread], check=True)
                print("PASS: PostgreSQL setup, cross-process reload, incremental history and counter reset")
            finally:
                subprocess.run([sys.executable, "-B", script, "--cleanup", thread], check=True)
