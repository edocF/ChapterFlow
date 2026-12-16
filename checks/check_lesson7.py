"""运行控制与事件流验收，不调用模型服务或 Docker。"""
import asyncio
import unittest
import tempfile
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from check_lesson4 import ScriptedProvider, call
from sandbox_support import OfflineSandboxManager
from chapterflow.agent.loop import AgentLoop
from chapterflow.sandbox.manager import SandboxUnavailable
from chapterflow.cli.runtime_console import run_interactive, present_turn

from chapterflow.runtime.runner import AgentRuntime


class FakeAgent:
    def __init__(self):
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = False
        self.cleaned = False
        self.mode = 'normal'

    async def process_direct(self, content, session_key, *, on_progress=None):
        self.entered.set()
        if on_progress is not None:
            on_progress('model_started')
        if self.mode == 'fail': raise RuntimeError('example failure')
        if self.mode == 'sandbox_fail': raise SandboxUnavailable('Sandbox policy changed; explicitly reset the execution environment')
        if self.mode == 'wait':
            try: await self.release.wait()
            finally:
                self.cancelled = True
                await asyncio.sleep(0)
                self.cleaned = True
        if self.mode == 'flood':
            for i in range(500):
                if on_progress is not None:
                    on_progress('message', text='x'*3000)
        return 'answer:' + content

    async def resume_direct(self, session_key, *, on_progress=None):
        return await self.process_direct('resumed',session_key,on_progress=on_progress)

class RuntimeChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.agent = FakeAgent()
        self.runtime = AgentRuntime(self.agent)
        self.addAsyncCleanup(self.runtime.close)

    async def test_started_progress_and_exactly_one_terminal_with_identity(self):
        turn = self.runtime.start('hello','chat:a')
        events = [event async for event in turn.events()]
        self.assertEqual([e.kind for e in events],['turn_started','model_started','turn_finished'])
        self.assertEqual(events[-1].status,'completed')
        self.assertEqual(await turn.wait(),'answer:hello')
        self.assertTrue(all(e.turn_id == turn.id and e.session_key == 'chat:a' for e in events))
        self.assertEqual([e.seq for e in events],sorted({e.seq for e in events}))

    async def test_cancel_reaches_work_and_cleanup_before_terminal(self):
        self.agent.mode='wait'
        turn=self.runtime.start('wait','a')
        await self.agent.entered.wait()
        self.assertTrue(await self.runtime.cancel(turn.id))
        events=[e async for e in turn.events()]
        self.assertTrue(self.agent.cancelled and self.agent.cleaned)
        self.assertEqual(events[-1].status,'cancelled')
        self.assertIsNone(await turn.wait())

    async def test_immediate_cancel_busy_and_stale_id(self):
        self.agent.mode='wait'
        first=self.runtime.start('wait','a')
        with self.assertRaisesRegex(RuntimeError,'already running'): self.runtime.start('other','a')
        self.assertFalse(await self.runtime.cancel('old-id'))
        await self.runtime.cancel(first.id)
        self.assertEqual(([e async for e in first.events()])[-1].status,'cancelled')
        second=self.runtime.start('next','a')
        await self.agent.entered.wait()
        self.assertFalse(await self.runtime.cancel(first.id))
        self.assertFalse(second.done)
        await self.runtime.cancel(second.id)

    async def test_failure_resume_and_closed_runtime(self):
        self.agent.mode='fail'
        turn=self.runtime.start('hello','a')
        events=[e async for e in turn.events()]
        self.assertEqual(events[-1].status,'failed')
        self.assertIn('RuntimeError',events[-1].text)
        self.agent.mode='normal'
        resumed=self.runtime.start(None,'a',resume=True)
        await resumed.wait()
        self.assertEqual(await resumed.wait(),'answer:resumed')
        await self.runtime.close()
        with self.assertRaisesRegex(RuntimeError,'closed'): self.runtime.start('x','a')

    async def test_no_reader_and_progress_overflow_cannot_block_terminal(self):
        self.agent.mode='flood'
        turn=self.runtime.start('many','a')
        await asyncio.wait_for(turn.wait(),1)
        events=[e async for e in turn.events()]
        self.assertEqual(events[0].kind,'turn_started')
        self.assertEqual(events[-1].status,'completed')
        self.assertLessEqual(len(events),129)
        self.assertGreater(turn.dropped_progress,0)
        self.assertTrue(all(len(e.text)<=2000 for e in events))
        replay=[e async for e in turn.events()]
        self.assertEqual(replay,events)

    async def test_live_subscribers_and_reconnect_have_independent_cursors(self):
        self.agent.mode='wait'
        turn=self.runtime.start('hello','chat:a')
        await self.agent.entered.wait()
        first=turn.events()
        self.assertEqual((await anext(first)).kind,'turn_started')
        self.assertEqual((await asyncio.wait_for(anext(first),1)).kind,'model_started')
        await first.aclose()
        self.assertFalse(turn.done)
        async def follow():
            return [event async for event in turn.events(after=1)]
        left=asyncio.create_task(follow())
        right=asyncio.create_task(follow())
        await asyncio.sleep(0)
        self.agent.release.set()
        left_events,right_events=await asyncio.wait_for(asyncio.gather(left,right),2)
        self.assertEqual(left_events,right_events)
        self.assertEqual([e.kind for e in left_events],['turn_finished'])
        self.assertEqual(turn.result,'answer:hello')

    async def test_slow_subscriber_replays_retained_history_after_overflow(self):
        self.agent.mode='flood'
        turn=self.runtime.start('many','a')
        stream=turn.events()
        self.assertEqual((await anext(stream)).seq,0)
        await turn.wait()
        remaining=[event async for event in stream]
        self.assertGreater(remaining[0].seq,1)
        self.assertLessEqual(len(remaining),128)
        self.assertEqual(remaining[-1].status,'completed')

    async def test_safe_domain_failure_retains_recovery_instructions(self):
        self.agent.mode='sandbox_fail'
        events=[e async for e in self.runtime.start('hello','a').events()]
        self.assertEqual(events[-1].status,'failed')
        self.assertIn('explicitly reset',events[-1].text)
        self.assertNotIn('--resume',events[-1].text)


class GraphRuntimeChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace=Path(self.temp.name)

    def make(self,provider):
        manager=OfflineSandboxManager(self.workspace)
        agent=AgentLoop(provider,self.workspace,checkpointer=InMemorySaver(),sandbox=manager)
        agent.context.build_model_messages=lambda history, **kwargs:[SystemMessage(content='test prefix'),*history]
        self.addAsyncCleanup(agent.close)
        runtime=AgentRuntime(agent)
        self.addAsyncCleanup(runtime.close)
        return agent,runtime,manager

    async def test_graph_emits_progress_without_persisting_events(self):
        provider=ScriptedProvider([
            AIMessage(content='I will inspect files',tool_calls=[call('list_dir',{'path':'/workspace'},'list')]),
            AIMessage(content='done'),
        ])
        agent,runtime,_=self.make(provider)
        turn=runtime.start('list files','a')
        events=[e async for e in turn.events()]
        self.assertEqual([e.kind for e in events],['turn_started','model_started','message','sandbox_preparing',
                          'tool_started','tool_finished','model_started','turn_finished'])
        tool_event=next(e for e in events if e.kind=='tool_started')
        self.assertEqual((tool_event.tool_name,tool_event.tool_call_id),('list_dir','list'))
        state=await agent.inspect_state('a')
        self.assertEqual(set(state.values),{'messages','iterations','sandbox'})
        self.assertFalse(any(isinstance(m,SystemMessage) for m in state.values['messages']))

    async def test_explicit_progress_callbacks_belong_to_each_graph_invocation(self):
        agent,_,_=self.make(ScriptedProvider([AIMessage(content='first'),AIMessage(content='second')]))
        first=[]
        second=[]
        await agent.process_direct('one','a',on_progress=lambda kind,**data:first.append(kind))
        await agent.process_direct('two','b',on_progress=lambda kind,**data:second.append(kind))
        self.assertEqual(first,['model_started'])
        self.assertEqual(second,['model_started'])
        for session in ('a','b'):
            state=await agent.inspect_state(session)
            self.assertEqual(set(state.values),{'messages','iterations'})
            self.assertNotIn('on_progress',repr(state.config))

    async def test_cancelled_tool_closes_checkpoint_and_preserves_binding(self):
        provider=ScriptedProvider([
            AIMessage(content='',tool_calls=[call('exec',{'command':'private-command'},'blocked')]),
            AIMessage(content='next turn works'),
        ])
        agent,runtime,manager=self.make(provider)
        entered=asyncio.Event()
        interrupted=asyncio.Event()
        async def blocked(*args,**kwargs):
            entered.set()
            try: await asyncio.Event().wait()
            finally: interrupted.set()
        manager.run=blocked
        turn=runtime.start('start slow tool','a')
        await entered.wait()
        binding=(await agent.inspect_state('a')).values['sandbox']
        await runtime.cancel(turn.id)
        events=[e async for e in turn.events()]
        self.assertEqual(events[-1].status,'cancelled')
        self.assertTrue(interrupted.is_set())
        self.assertNotIn('private-command',repr(events))
        state=await agent.inspect_state('a')
        self.assertEqual(state.next,())
        self.assertEqual(state.values['sandbox'],binding)
        receipts=[m for m in state.values['messages'] if isinstance(m,ToolMessage)]
        self.assertEqual(len(receipts),1)
        self.assertIn('may have partially run',receipts[0].content)
        self.assertEqual(await runtime.start('next','a').wait(),'next turn works')

    async def test_model_error_is_a_failed_turn(self):
        agent,runtime,_=self.make(ScriptedProvider([
            AIMessage(content='provider failure',response_metadata={'finish_reason':'error'})
        ]))
        turn=runtime.start('hello','a')
        events=[e async for e in turn.events()]
        self.assertEqual(events[-1].status,'failed')
        self.assertTrue((await agent.inspect_state('a')).next)

    async def test_cancel_during_model_request_closes_turn_without_fake_tool_results(self):
        entered=asyncio.Event()
        class BlockingProvider(ScriptedProvider):
            async def chat(self,**kwargs):
                entered.set()
                await asyncio.Event().wait()
        agent,runtime,_=self.make(BlockingProvider([]))
        turn=runtime.start('hello','a')
        await entered.wait()
        await runtime.cancel(turn.id)
        self.assertEqual(turn.status,'cancelled')
        state=await agent.inspect_state('a')
        self.assertEqual(state.next,())
        self.assertFalse(any(isinstance(m,ToolMessage) for m in state.values['messages']))
        self.assertEqual(state.values['messages'][0].content,'hello')

    async def test_cancel_resume_during_reconnection_closes_pending_calls(self):
        agent,runtime,manager=self.make(ScriptedProvider([AIMessage(content='seed')]))
        await agent.process_direct('seed','a')
        binding=await manager.prepare('a',None)
        await agent.graph.aupdate_state(agent._run_config('a'),{
            'sandbox':binding,
            'messages':[AIMessage(content='',tool_calls=[call('exec',{'command':'pending'},'pending')])],
        },as_node='prepare_sandbox')
        manager._clients.clear()  # A restored process has no cached SDK connection.
        entered=asyncio.Event()
        async def reconnect(*args):
            entered.set()
            await asyncio.Event().wait()
        manager.prepare=reconnect
        turn=runtime.start(None,'a',resume=True)
        await asyncio.wait_for(entered.wait(), timeout=5)
        await runtime.cancel(turn.id)
        self.assertEqual(turn.status,'cancelled')
        state=await agent.inspect_state('a')
        self.assertEqual(state.next,())
        self.assertEqual(state.values['sandbox'],binding)
        self.assertTrue(any(isinstance(m,ToolMessage) and m.tool_call_id=='pending' for m in state.values['messages']))

    async def test_cancellation_pairs_calls_with_current_request_even_if_id_was_reused(self):
        agent,runtime,manager=self.make(ScriptedProvider([
            AIMessage(content='',tool_calls=[call('list_dir',{'path':'/workspace'},'reused')]),
            AIMessage(content='seed'),
            AIMessage(content='',tool_calls=[call('exec',{'command':'pending'},'reused')]),
        ]))
        await runtime.start('seed','a').wait()
        entered=asyncio.Event()
        async def blocked(*args,**kwargs):
            entered.set();await asyncio.Event().wait()
        manager.run=blocked
        turn=runtime.start('slow','a')
        await entered.wait();await runtime.cancel(turn.id)
        state=await agent.inspect_state('a')
        receipts=[m for m in state.values['messages'] if isinstance(m,ToolMessage) and m.tool_call_id=='reused']
        self.assertEqual(len(receipts),2)
        self.assertIn('may have partially run',receipts[-1].content)


class ConsoleChecks(unittest.IsolatedAsyncioTestCase):
    def test_real_cli_input_can_stop_and_then_start_again(self):
        env={**os.environ,'PYTHONIOENCODING':'utf-8','PYTHONUNBUFFERED':'1'}
        process=subprocess.Popen([sys.executable,'-u','-B',__file__,'--cli-worker'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
            encoding='utf-8',env=env)
        lines=queue.Queue()
        captured=[]
        def read_output():
            for line in process.stdout: lines.put(line)
            lines.put(None)
        threading.Thread(target=read_output,daemon=True).start()
        def send(text):
            process.stdin.write(text+'\n');process.stdin.flush()
        def until(fragment):
            deadline=time.monotonic()+25
            while time.monotonic()<deadline:
                line=lines.get(timeout=max(.1,deadline-time.monotonic()))
                if line is None: raise AssertionError('CLI exited early: '+''.join(captured)[-2000:])
                captured.append(line)
                if fragment in line: return
            raise AssertionError('CLI did not emit '+fragment)
        try:
            send('slow');until('demo 开始')
            send('another');until('仍在运行')
            send('/stop');until('[已取消]')
            send('next');until('[完成]')
            send('/exit')
            self.assertEqual(process.wait(timeout=15),0)
            self.assertIn('reply:next',''.join(captured))
            self.assertEqual(sum('[已取消]' in line for line in captured),1)
        finally:
            if process.poll() is None:
                process.kill();process.wait(timeout=5)
            process.stdin.close();process.stdout.close()

    async def test_stop_is_read_while_agent_is_running_and_busy_input_is_rejected(self):
        agent=FakeAgent();agent.mode='wait'
        runtime=AgentRuntime(agent)
        lines=iter(['hello','second message','/stop','/exit'])
        output=[]
        async def reader(prompt):
            line=next(lines)
            if line != 'hello': await agent.entered.wait()
            return line
        await asyncio.wait_for(run_interactive(runtime,'a',output.append,read_input=reader),2)
        self.assertTrue(agent.cancelled and agent.cleaned)
        self.assertTrue(any('仍在运行' in line for line in output))
        self.assertEqual(sum('[已取消]' in line for line in output),1)

    async def test_eof_cancels_work_and_drains_terminal_event(self):
        agent=FakeAgent();agent.mode='wait'
        runtime=AgentRuntime(agent)
        calls=0
        output=[]
        async def reader(prompt):
            nonlocal calls
            calls+=1
            if calls==1: return 'hello'
            await agent.entered.wait()
            return None
        await asyncio.wait_for(run_interactive(runtime,'a',output.append,read_input=reader),2)
        self.assertTrue(agent.cleaned)
        self.assertEqual(sum('[已取消]' in line for line in output),1)

    async def test_display_preserves_full_final_answer_and_failure_status(self):
        agent=FakeAgent();runtime=AgentRuntime(agent)
        self.addAsyncCleanup(runtime.close)
        output=[]
        text='[literal markup]'+'x'*15000
        turn=runtime.start(text,'a')
        self.assertEqual(await present_turn(turn,output.append),'completed')
        self.assertTrue(any('answer:'+text in line for line in output))
        agent.mode='fail'
        self.assertEqual(await present_turn(runtime.start('fail','a'),output.append),'failed')
        self.assertTrue(any('[失败]' in line for line in output))

    async def test_cancel_input_wait_still_cleans_work_and_reports_terminal(self):
        agent=FakeAgent();agent.mode='wait'
        runtime=AgentRuntime(agent)
        reading=asyncio.Event()
        count=0
        output=[]
        async def reader(prompt):
            nonlocal count
            count+=1
            if count==1: return 'hello'
            reading.set()
            await asyncio.Event().wait()
        task=asyncio.create_task(run_interactive(runtime,'a',output.append,read_input=reader))
        await reading.wait();await agent.entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertTrue(agent.cleaned)
        self.assertEqual(sum('[已取消]' in line for line in output),1)


def cli_worker():
    """实际 Typer/输入线程/显示路径；只替换外部资源，不连接模型或数据库。"""
    from chapterflow.cli import commands
    from chapterflow.config.schema import Config
    class ConsoleAgent:
        async def process_direct(self,content,session_key,*,on_progress=None):
            on_progress('model_started')
            if content=='slow':
                on_progress('tool_started',tool_name='demo',tool_call_id='one')
                await asyncio.Event().wait()
            return 'reply:'+content
        async def close(self): pass
    @asynccontextmanager
    async def saver(dsn): yield InMemorySaver()
    with patch('chapterflow.config.loader.load_config',return_value=Config()), \
         patch.object(commands,'_make_provider',return_value=object()), \
         patch.object(commands,'_make_livingbook_loop',new=AsyncMock(return_value=ConsoleAgent())), \
         patch('chapterflow.session.checkpoint.open_checkpointer',saver), \
         patch('chapterflow.tracing.init_langfuse'),patch('chapterflow.tracing.flush_langfuse'):
        commands.app(args=['agent','-s','console-check'])


if __name__=='__main__':
    if sys.argv[1:]==['--cli-worker']: cli_worker()
    else: unittest.main(verbosity=2)
