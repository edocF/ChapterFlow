"""子 Agent 离线检查：模型、沙箱和 checkpoint 均使用本地替身。"""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from check_lesson4 import ScriptedProvider, call
from sandbox_support import OfflineSandboxManager
from chapterflow.agent.loop import AgentLoop
from chapterflow.agent.subagent import SubagentGroup, SubagentRunner
from chapterflow.runtime.runner import AgentRuntime


class ToolRecordingProvider(ScriptedProvider):
    def __init__(self, responses):
        super().__init__(responses)
        self.tool_sets = []

    async def chat(self, **kwargs):
        self.tool_sets.append({tool.name for tool in kwargs.get('tools', [])})
        return await super().chat(**kwargs)


class ParentAndChildProvider(ScriptedProvider):
    """按调用角色选脚本，后台交错执行时不依赖全局调用顺序。"""
    def __init__(self, parent_responses, child_responses):
        super().__init__([])
        self.parent = ToolRecordingProvider(parent_responses)
        self.child = ToolRecordingProvider(child_responses)

    async def chat(self, **kwargs):
        is_child = (kwargs.get('config') or {}).get('metadata', {}).get('agent_role') == 'subagent'
        return await (self.child if is_child else self.parent).chat(**kwargs)


class SubagentChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.manager = OfflineSandboxManager(self.workspace)
        self.addAsyncCleanup(self.manager.close)

    def parent(self, provider):
        agent = AgentLoop(provider, self.workspace, checkpointer=InMemorySaver(), sandbox=self.manager)
        agent.context.build_model_messages = lambda history, **kwargs: [SystemMessage(content='parent instructions'), *history]
        runtime = AgentRuntime(agent)
        self.addAsyncCleanup(runtime.close)
        return agent, runtime

    async def child_config(self):
        binding = await self.manager.prepare('parent:a', None)
        return {'configurable': {'thread_id': 'parent:a', 'sandbox': binding}}

    async def test_child_uses_compiled_graph_and_explicitly_disables_checkpoint(self):
        child = SubagentRunner(ScriptedProvider([AIMessage(content='done')]), self.manager, 'offline')
        self.assertIs(child.graph.checkpointer, False)
        self.assertTrue({'agent', 'tools', 'finish_limit'} <= set(child.graph.get_graph().nodes))
        self.assertIn('done', await child.run('Inspect.', config=await self.child_config()))

    async def test_concurrent_invocations_of_one_child_graph_keep_messages_separate(self):
        both_entered = asyncio.Event()
        started = set()
        seen = []
        class InterleavedProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                messages = list(kwargs['messages'])
                task = next(m.content for m in messages if isinstance(m, HumanMessage))
                seen.append(messages)
                started.add(task)
                if len(started) == 2:
                    both_entered.set()
                await both_entered.wait()
                return AIMessage(content='finding:' + task)
        child = SubagentRunner(InterleavedProvider([]), self.manager, 'offline')
        config = await self.child_config()
        first, second = await asyncio.wait_for(asyncio.gather(
            child.run('Task A', config=config), child.run('Task B', config=config),
        ), 2)
        self.assertIn('finding:Task A', first)
        self.assertIn('finding:Task B', second)
        self.assertTrue(all(len(messages) == 2 for messages in seen))

    async def test_background_start_returns_before_work_and_wait_collects_result(self):
        entered, release = asyncio.Event(), asyncio.Event()
        class SlowProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                entered.set()
                await release.wait()
                return AIMessage(content='child finding')
        group = SubagentGroup(SubagentRunner(SlowProvider([]), self.manager, 'offline'))
        self.addAsyncCleanup(group.close)
        task_id = group.start('Read files.', config=await self.child_config())
        await asyncio.wait_for(entered.wait(), 2)
        self.assertIn(task_id, group.uncollected_ids)
        # start 已返回，父仍能执行自己的代码；此时子任务还在等 release。
        release.set()
        self.assertIn('child finding', await asyncio.wait_for(group.wait(task_id), 2))
        self.assertFalse(group.uncollected_ids)

    async def test_group_limit_and_close_cancel_all_unfinished_children(self):
        cleaned = []
        entered = asyncio.Event()
        class SlowProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cleaned.append(True)
        group = SubagentGroup(SubagentRunner(SlowProvider([]), self.manager, 'offline'), max_tasks=2)
        self.addAsyncCleanup(group.close)
        config = await self.child_config()
        group.start('First.', config=config)
        group.start('Second.', config=config)
        await asyncio.wait_for(entered.wait(), 2)
        await asyncio.sleep(0)
        with self.assertRaises(ValueError):
            group.start('Too many.', config=config)
        await group.close()
        self.assertEqual(len(cleaned), 2)

    async def test_parent_continues_work_then_collects_child_with_fresh_context(self):
        task = 'Read /workspace/note.txt and return one finding.'
        provider = ParentAndChildProvider([
            AIMessage(content='', tool_calls=[call('spawn_subagent', {'task': task}, 'spawn')]),
            AIMessage(content='', tool_calls=[call('read_file', {'path': '/workspace/note.txt'}, 'parent-read')]),
            AIMessage(content='Premature final answer.'),
            AIMessage(content='Parent answer based on the finding.'),
        ], [
            AIMessage(content='', tool_calls=[call('read_file', {'path': '/workspace/note.txt'}, 'child-read')]),
            AIMessage(content='The file contains lesson4-check.'),
        ])
        agent, runtime = self.parent(provider)
        turn = runtime.start('private-parent-message', 'parent:a')
        self.assertEqual(await turn.wait(), 'Parent answer based on the finding.')
        self.assertEqual(provider.child.tool_sets[0], {'read_file', 'list_dir'})
        self.assertIn('spawn_subagent', provider.parent.tool_sets[0])
        self.assertIn('wait_subagent', provider.parent.tool_sets[0])
        child_input = provider.child.seen[0][0]
        self.assertEqual(len(child_input), 2)
        self.assertIsInstance(child_input[0], SystemMessage)
        self.assertIsInstance(child_input[1], HumanMessage)
        self.assertIn(task, child_input[1].content)
        self.assertNotIn('private-parent-message', repr(child_input))
        self.assertIn('lesson4-check', repr(provider.child.seen[1][0]))
        state = await agent.inspect_state('parent:a')
        self.assertEqual(set(agent.checkpointer.storage['parent:a']), {''})
        receipts = [m for m in state.values['messages'] if isinstance(m, ToolMessage)]
        self.assertEqual([m.name for m in receipts], ['spawn_subagent', 'read_file', 'wait_subagent'])
        task_id = json.loads(receipts[0].content)['task_id']
        wait_call = next(m for m in state.values['messages'] if isinstance(m, AIMessage) and any(c['name'] == 'wait_subagent' for c in m.tool_calls))
        self.assertEqual(wait_call.tool_calls[0]['args']['task_id'], task_id)
        self.assertIn('lesson4-check', receipts[-1].content)
        self.assertNotIn('child-read', [m.tool_call_id for m in receipts])
        self.assertEqual(state.next, ())
        self.assertTrue(state.values['sandbox'])
        events = [event async for event in turn.events()]
        self.assertTrue(any(e.kind == 'tool_started' and e.tool_name == 'spawn_subagent' for e in events))
        self.assertTrue(any(e.kind == 'tool_started' and e.tool_name == 'wait_subagent' for e in events))
        self.assertEqual(events[-1].status, 'completed')

    async def test_child_cannot_execute_write_or_delegate_again(self):
        provider = ToolRecordingProvider([
            AIMessage(content='', tool_calls=[
                call('exec', {'command': 'touch /workspace/forbidden'}, 'exec'),
                call('write_file', {'path': 'forbidden', 'content': 'bad'}, 'write'),
                call('spawn_subagent', {'task': 'recurse'}, 'nested'),
                call('wait_subagent', {'task_id': 'other'}, 'wait'),
            ]),
            AIMessage(content='Those tools are unavailable.'),
        ])
        child = SubagentRunner(provider, self.manager, 'offline')
        config = await self.child_config()
        result = await child.run('Try forbidden tools.', config=config)
        self.assertIn('unavailable', result)
        receipts = [m for m in provider.seen[1][0] if isinstance(m, ToolMessage)]
        self.assertEqual(len(receipts), 4)
        self.assertTrue(all('not found' in m.content for m in receipts))
        files = await self.manager.filesystem(config, 'list', path='/workspace')
        self.assertNotIn('forbidden', [entry['name'] for entry in files['entries']])

    async def test_last_model_call_does_not_execute_unanswerable_tool_calls(self):
        provider = ScriptedProvider([
            AIMessage(content='', tool_calls=[call('read_file', {'path': 'note.txt'}, 'late')]),
        ])
        child = SubagentRunner(provider, self.manager, 'offline', max_iterations=1)
        config = await self.child_config()
        operations = []
        original = self.manager.filesystem
        async def recording(*args, **kwargs):
            operations.append(args)
            return await original(*args, **kwargs)
        self.manager.filesystem = recording
        result = await child.run('Inspect.', config=config)
        self.assertIn('model-call limit', result)
        self.assertFalse(operations)
        self.assertEqual(len(provider.seen), 1)

    async def test_timeout_stops_child_and_preserves_parent_sandbox(self):
        cleaned = asyncio.Event()
        class BlockingProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                try:
                    await asyncio.Event().wait()
                finally:
                    cleaned.set()
        child = SubagentRunner(BlockingProvider([]), self.manager, 'offline', timeout=.02)
        config = await self.child_config()
        result = await asyncio.wait_for(child.run('Wait.', config=config), 2)
        self.assertIn('time limit', result)
        self.assertTrue(cleaned.is_set())
        result = await self.manager.filesystem(config, 'read', path='/workspace/note.txt')
        self.assertIn('lesson4-check', result['content'])

    async def test_cancelling_parent_cancels_child_and_closes_parent_checkpoint(self):
        entered, cleaned, parent_ready = asyncio.Event(), asyncio.Event(), asyncio.Event()
        class BlockingChildProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cleaned.set()
        class ParentProvider(ToolRecordingProvider):
            async def chat(self, **kwargs):
                result = await super().chat(**kwargs)
                if len(self.seen) == 2:
                    parent_ready.set()
                return result
        provider = ParentAndChildProvider([], [])
        provider.child = BlockingChildProvider([])
        provider.parent = ParentProvider([
            AIMessage(content='', tool_calls=[call('spawn_subagent', {'task': 'Wait for results.'}, 'spawn')]),
            AIMessage(content='Premature final answer.'),
            AIMessage(content='Next turn works.'),
        ])
        agent, runtime = self.parent(provider)
        turn = runtime.start('Delegate.', 'parent:a')
        await asyncio.wait_for(asyncio.gather(entered.wait(), parent_ready.wait()), 2)
        async def waiting_for_child():
            async for event in turn.events():
                if event.kind == 'tool_started' and event.tool_name == 'wait_subagent':
                    return
        await asyncio.wait_for(waiting_for_child(), 2)
        binding = (await agent.inspect_state('parent:a')).values['sandbox']
        self.assertTrue(await asyncio.wait_for(runtime.cancel(turn.id), 2))
        self.assertTrue(cleaned.is_set())
        state = await agent.inspect_state('parent:a')
        self.assertEqual(state.next, ())
        self.assertEqual(state.values['sandbox'], binding)
        receipt = next(m for m in state.values['messages'] if isinstance(m, ToolMessage) and m.name == 'wait_subagent')
        self.assertIn('cancelled', receipt.content)
        self.assertEqual(await runtime.start('Next.', 'parent:a').wait(), 'Next turn works.')

    async def test_missing_parent_binding_is_rejected_before_model_call(self):
        provider = ScriptedProvider([])
        child = SubagentRunner(provider, self.manager, 'offline')
        with self.assertRaises(ValueError):
            await child.run('Read files.', config={'configurable': {'thread_id': 'parent:a'}})
        self.assertFalse(provider.seen)

    async def test_empty_tasks_and_invalid_budgets_are_rejected(self):
        with self.assertRaises(ValueError):
            SubagentRunner(ScriptedProvider([]), self.manager, 'offline', max_iterations=0)
        child = SubagentRunner(ScriptedProvider([]), self.manager, 'offline')
        with self.assertRaises(ValueError):
            await child.run('   ', config=await self.child_config())

    async def test_unknown_ids_and_child_failure_do_not_leave_uncollected_results(self):
        class FailedProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                raise RuntimeError('private provider detail')
        group = SubagentGroup(SubagentRunner(FailedProvider([]), self.manager, 'offline'))
        self.addAsyncCleanup(group.close)
        self.assertIn('unknown', await group.wait('old-id'))
        task_id = group.start('Inspect.', config=await self.child_config())
        result = await group.wait(task_id)
        self.assertIn('RuntimeError', result)
        self.assertNotIn('private provider detail', result)
        self.assertFalse(group.uncollected_ids)
        self.assertEqual(await group.wait(task_id), result)
        other = SubagentGroup(group.runner)
        self.addAsyncCleanup(other.close)
        self.assertIn('unknown', await other.wait(task_id))

    async def check_parent_stops_while_child_is_running(self, *, fail=False, exhaust_budget=False):
        child_entered, child_cleaned, parent_working = asyncio.Event(), asyncio.Event(), asyncio.Event()
        class ChildProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                child_entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    child_cleaned.set()
        class ParentProvider(ScriptedProvider):
            async def chat(self, **kwargs):
                if not self.seen:
                    return await super().chat(**kwargs)
                await child_entered.wait()
                parent_working.set()
                if fail:
                    raise RuntimeError('parent model failed')
                if exhaust_budget:
                    return AIMessage(content='Premature final answer.')
                await asyncio.Event().wait()
        provider = ParentAndChildProvider([], [])
        provider.child = ChildProvider([])
        provider.parent = ParentProvider([
            AIMessage(content='', tool_calls=[call('spawn_subagent', {'task': 'Inspect.'}, 'spawn')]),
        ])
        agent, runtime = self.parent(provider)
        if exhaust_budget:
            agent.max_iterations = 2
        turn = runtime.start('Delegate.', 'parent:a')
        await asyncio.wait_for(parent_working.wait(), 2)
        if not fail and not exhaust_budget:
            await asyncio.wait_for(runtime.cancel(turn.id), 2)
        await asyncio.wait_for(turn.wait(), 2)
        self.assertTrue(child_cleaned.is_set())
        state = await agent.inspect_state('parent:a')
        # 模型异常保留可恢复位置；取消和预算收尾应结束图。
        if not fail:
            self.assertEqual(state.next, ())
        self.assertNotIn('SubagentGroup', repr(state.values))
        if fail:
            self.assertEqual(turn.status, 'failed')
        elif exhaust_budget:
            self.assertIn('no response', turn.result)
        else:
            self.assertEqual(turn.status, 'cancelled')

    async def test_cancel_during_parent_work_still_cleans_background_children(self):
        await self.check_parent_stops_while_child_is_running()

    async def test_parent_failure_still_cleans_background_children(self):
        await self.check_parent_stops_while_child_is_running(fail=True)

    async def test_parent_budget_limit_cleans_children_and_closes_pending_wait(self):
        await self.check_parent_stops_while_child_is_running(exhaust_budget=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
