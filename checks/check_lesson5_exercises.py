"""第 5 课验收：配置、上下文、上限收尾与恢复。

Run one step, e.g.:
python -B checks/check_lesson5_exercises.py ExerciseChecks.test_step3_context
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from check_lesson5 import ScriptedProvider
from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.loop import AgentLoop, NO_RESPONSE
from chapterflow.config.schema import Config


class ExerciseChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        project = Path(__file__).resolve().parents[1]
        self.temp = tempfile.TemporaryDirectory(prefix=".lesson5-exercise-", dir=project)
        self.workspace = Path(self.temp.name).resolve()
        assert self.workspace.is_relative_to(project)
        self.addCleanup(self.temp.cleanup)

    def test_step1_config(self):
        key = "CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN"
        dsn = "postgresql://postgres:example@127.0.0.1:5432/mydb"
        with patch.dict(os.environ, {key: dsn}):
            config = Config()
        self.assertTrue(hasattr(config, "checkpoint"), "步骤 1：把 CheckpointConfig 接入根 Config")
        self.assertEqual(config.checkpoint.postgres_dsn.get_secret_value(), dsn)
        self.assertNotIn("example", str(config.model_dump()))

    def test_step3_context(self):
        builder = ContextBuilder(self.workspace)
        calls = [{"name": "read_file", "args": {"path": "x"}, "id": "call-1"}]
        history = [HumanMessage(content="previous"), AIMessage(content="previous answer"),
                   HumanMessage(content="current"), AIMessage(content="", tool_calls=calls),
                   ToolMessage(content="contents", tool_call_id="call-1")]
        original = list(history)
        result = builder.build_model_messages(history)
        self.assertEqual(history, original, "必须保留原历史，不在上面插入消息")
        self.assertIsInstance(result[0], SystemMessage)
        self.assertEqual(result[1:3], history[:2])
        self.assertIsInstance(result[3], HumanMessage)
        self.assertTrue(result[3].content.startswith("<environment_context>"))
        self.assertEqual(result[4:], history[2:])
        with self.assertRaises(ValueError):
            builder.build_model_messages([])

    async def test_step4_limit(self):
        agent = AgentLoop(ScriptedProvider(), self.workspace, checkpointer=InMemorySaver())
        calls = [{"id": str(i), "name": "write_file", "args": {}} for i in range(2)]
        update = await agent._finish_limit_node({"messages": [AIMessage(content="", tool_calls=calls)], "iterations": 20})
        messages = update["messages"]
        self.assertEqual([m.tool_call_id for m in messages[:-1]], ["0", "1"])
        self.assertTrue(all("not executed" in m.content for m in messages[:-1]))
        self.assertIsInstance(messages[-1], AIMessage)
        self.assertEqual(messages[-1].content, NO_RESPONSE)
        self.assertFalse(messages[-1].tool_calls)

    async def test_step4_resume(self):
        agent = AgentLoop(ScriptedProvider(fail_first=True), self.workspace, checkpointer=InMemorySaver())
        with self.assertRaisesRegex(RuntimeError, "controlled model failure"):
            await agent.process_direct("original", "exercise:resume")
        self.assertEqual(await agent.resume_direct("exercise:resume"), "answer")
        snapshot = await agent.inspect_state("exercise:resume")
        self.assertEqual(snapshot.next, ())
        self.assertEqual([m.content for m in snapshot.values["messages"]], ["original", "answer"])
        with self.assertRaises(ValueError):
            await agent.resume_direct("exercise:nonexistent")

    async def test_resume_completed_thread_returns_saved_answer(self):
        agent = AgentLoop(ScriptedProvider(), self.workspace, checkpointer=InMemorySaver())
        await agent.process_direct("original", "exercise:finished")
        self.assertEqual(await agent.resume_direct("exercise:finished"), "answer")
        snapshot = await agent.inspect_state("exercise:finished")
        self.assertEqual(len(snapshot.values["messages"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
