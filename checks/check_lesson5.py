"""Instructor checks: python -B checks/check_lesson5.py (no model or database)."""

import tempfile
import unittest
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from chapterflow.agent.loop import AgentLoop, cancel_tool_call
from chapterflow.config.schema import CheckpointConfig
from chapterflow.providers.base import LLMProvider


class ScriptedProvider(LLMProvider):
    def __init__(self, fail_first=False):
        super().__init__()
        self.seen = []
        self.fail_first = fail_first

    def get_default_model(self):
        return "offline"

    async def chat(self, messages, **kwargs):
        self.seen.append(list(messages))
        if self.fail_first:
            self.fail_first = False
            raise RuntimeError("controlled model failure")
        return AIMessage(content="answer")


class TeacherChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        project = Path(__file__).resolve().parents[1]
        self.temp = tempfile.TemporaryDirectory(prefix=".lesson5-check-", dir=project)
        self.workspace = Path(self.temp.name).resolve()
        assert self.workspace.is_relative_to(project)
        self.addCleanup(self.temp.cleanup)

    def make_agent(self, provider=None, saver=None):
        provider = provider or ScriptedProvider()
        agent = AgentLoop(provider, self.workspace, checkpointer=saver or InMemorySaver())
        # Test double for the learner-owned context method. It deliberately does
        # not implement the environment-insertion exercise.
        agent.context.build_model_messages = lambda history: [SystemMessage(content="test prefix"), *history]
        return agent, provider

    def test_config_validates_without_revealing_dsn(self):
        config = CheckpointConfig(postgres_dsn="postgresql://postgres:example@127.0.0.1:5432/mydb")
        self.assertNotIn("example", repr(config))
        with self.assertRaises(ValidationError) as error:
            CheckpointConfig(postgres_dsn="mysql://secret-value")
        self.assertNotIn("secret-value", str(error.exception))

    async def test_incremental_turns_isolation_and_counter_reset(self):
        agent, provider = self.make_agent()
        await agent.process_direct("first", "check:a")
        await agent.process_direct("second", "check:a")
        snapshot = await agent.graph.aget_state(agent._run_config("check:a"))
        self.assertEqual([m.content for m in snapshot.values["messages"]], ["first", "answer", "second", "answer"])
        self.assertEqual(snapshot.values["iterations"], 1)
        self.assertFalse(any(isinstance(m, SystemMessage) for m in snapshot.values["messages"]))
        self.assertEqual([m.content for m in provider.seen[-1]], ["test prefix", "first", "answer", "second"])
        await agent.process_direct("other", "check:b")
        other = await agent.graph.aget_state(agent._run_config("check:b"))
        self.assertEqual(len(other.values["messages"]), 2)

    async def test_failed_thread_rejects_new_input_and_framework_resume_is_possible(self):
        agent, _ = self.make_agent(ScriptedProvider(fail_first=True))
        with self.assertRaisesRegex(RuntimeError, "controlled model failure"):
            await agent.process_direct("original", "check:failure")
        with self.assertRaisesRegex(RuntimeError, "resume"):
            await agent.process_direct("must not append", "check:failure")
        config = agent._run_config("check:failure")
        snapshot = await agent.graph.aget_state(config)
        self.assertEqual(snapshot.next, ("agent",))
        self.assertEqual([m.content for m in snapshot.values["messages"]], ["original"])
        # Verify the teacher's graph wiring, without supplying resume_direct's answer.
        await agent.graph.ainvoke(None, config=config, durability="sync")
        snapshot = await agent.graph.aget_state(config)
        self.assertEqual(snapshot.next, ())
        self.assertEqual(len(snapshot.values["messages"]), 2)

    def test_single_call_cancellation_example_and_limit_route(self):
        call = {"id": "call-a", "name": "write_file", "args": {}}
        result = cancel_tool_call(call)
        self.assertEqual(result.tool_call_id, "call-a")
        self.assertEqual(result.name, "write_file")
        self.assertIn("not executed", result.content)
        agent, _ = self.make_agent()
        response = AIMessage(content="", tool_calls=[call])
        self.assertEqual(agent._should_continue({"messages": [response], "iterations": agent.max_iterations}), "finish_limit")


if __name__ == "__main__":
    unittest.main(verbosity=2)
