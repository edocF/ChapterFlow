"""会话沙箱与 checkpoint 接线检查，无模型、Docker 或数据库调用。"""

import asyncio
import tempfile
import unittest
from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from check_lesson4 import ScriptedProvider, call
from sandbox_support import OfflineSandboxManager
from chapterflow.agent.loop import AgentLoop
from chapterflow.session.lock import SessionGuard


class GraphChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)

    def make(self, responses, saver=None, manager=None, **kwargs):
        manager = manager or OfflineSandboxManager(self.workspace)
        provider = ScriptedProvider(responses)
        agent = AgentLoop(provider, self.workspace, checkpointer=saver or InMemorySaver(), sandbox=manager, **kwargs)
        agent.context.build_model_messages = lambda history, **kwargs: [SystemMessage(content='test prefix'),*history]
        return agent,provider,manager

    async def test_pure_chat_and_limit_do_not_allocate_sandbox(self):
        agent,_,manager = self.make([AIMessage(content='hello')])
        self.assertEqual(await agent.process_direct('hi','a'),'hello')
        self.assertEqual(manager.gateway.creates,0)
        agent,_,manager = self.make([AIMessage(content='',tool_calls=[call('exec',{'command':'pwd'},'one')])],max_iterations=1)
        await agent.process_direct('limited','b')
        self.assertEqual(manager.gateway.creates,0)

    async def test_binding_persisted_before_tools_and_reconnected_after_restart(self):
        saver = InMemorySaver()
        agent,_,manager = self.make([
            AIMessage(content='',tool_calls=[call('write_file',{'path':'memo.txt','content':'会话资料'},'write')]),
            AIMessage(content='saved'),
        ],saver=saver)
        await agent.process_direct('save','a')
        state = await agent.inspect_state('a')
        binding = state.values['sandbox']
        history = [snapshot async for snapshot in agent.graph.aget_state_history(agent._run_config('a'))]
        self.assertTrue(any(s.values.get('sandbox') and s.next == ('tools',) for s in history))
        await manager.close()
        restored = OfflineSandboxManager(self.workspace,gateway=manager.gateway)
        next_agent,provider,_ = self.make([
            AIMessage(content='',tool_calls=[call('read_file',{'path':'memo.txt'},'read')]),AIMessage(content='read'),
        ],saver=saver,manager=restored)
        await next_agent.process_direct('read','a')
        result = [m.content for m in provider.seen[1][0] if isinstance(m,ToolMessage) and m.tool_call_id=='read']
        self.assertIn('会话资料',result[0])
        self.assertEqual((await next_agent.inspect_state('a')).values['sandbox'],binding)
        self.assertEqual(restored.gateway.creates,1)

    async def test_same_guard_rejects_concurrent_session(self):
        guard = SessionGuard()
        entered, release = asyncio.Event(),asyncio.Event()
        async def first():
            async with guard.hold('same'):
                entered.set();await release.wait()
        task=asyncio.create_task(first());await entered.wait()
        try:
            with self.assertRaisesRegex(RuntimeError,'already running'):
                async with guard.hold('same'): pass
        finally:
            release.set();await task

    async def test_inspection_only_agent_needs_no_model_provider(self):
        agent = AgentLoop(None, self.workspace, checkpointer=InMemorySaver(), sandbox=OfflineSandboxManager(self.workspace))
        self.assertFalse((await agent.inspect_state('inspect')).values)

    async def test_reset_closes_unanswered_calls_without_claiming_they_never_ran(self):
        agent,_,manager = self.make([AIMessage(content='hello')])
        await agent.process_direct('hi','a')
        binding = await manager.prepare('a',None)
        await agent.graph.aupdate_state(agent._run_config('a'), {
            'messages':[AIMessage(content='',tool_calls=[call('exec',{'command':'long work'},'pending')])],
            'sandbox':binding,
        },as_node='prepare_sandbox')
        self.assertEqual((await agent.inspect_state('a')).next, ('tools',))
        await agent.reset_sandbox('a')
        state = await agent.inspect_state('a')
        receipt = next(m for m in state.values['messages'] if isinstance(m,ToolMessage) and m.tool_call_id=='pending')
        self.assertIn('may have partially run',receipt.content)
        self.assertEqual(state.next,())

    async def test_explicit_reset_destroys_environment_and_keeps_conversation(self):
        agent,_,manager=self.make([
            AIMessage(content='',tool_calls=[call('write_file',{'path':'memo.txt','content':'data'},'write')]),
            AIMessage(content='saved'),
        ])
        await agent.process_direct('save','a')
        binding=(await agent.inspect_state('a')).values['sandbox']
        await agent.reset_sandbox('a')
        state=await agent.inspect_state('a')
        self.assertIsNone(state.values['sandbox'])
        self.assertEqual(state.next,())
        self.assertEqual(state.values['messages'][0].content,'save')
        self.assertTrue(manager.gateway.clients[binding['id']].destroyed)


if __name__ == '__main__':
    unittest.main(verbosity=2)
