"""真实 PostgreSQL + Docker 取消验收；不请求模型服务，只清理本次测试会话。"""
import asyncio
import shlex
import uuid

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from check_lesson4 import ScriptedProvider, call
from chapterflow.agent.loop import AgentLoop
from chapterflow.config.loader import load_config
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.session.checkpoint import open_checkpointer, require_postgres_dsn, run_async
from chapterflow.session.lock import SessionGuard


async def check():
    settings=load_config()
    dsn=require_postgres_dsn(settings)
    session='runtime-live:'+uuid.uuid4().hex
    script="import os,time;open('/workspace/cancel_pid','w').write(str(os.getpid()));open('/workspace/started.txt','w').write('started');time.sleep(120);open('/workspace/finished.txt','w').write('must-not-finish')"
    command='/usr/local/bin/python -I -c '+shlex.quote(script)
    async with open_checkpointer(dsn) as saver:
        manager=SandboxManager(settings.sandbox,settings.workspace_path)
        provider=ScriptedProvider([AIMessage(content='',tool_calls=[call('exec',{'command':command},'slow')])])
        agent=AgentLoop(provider,settings.workspace_path,checkpointer=saver,sandbox=manager,session_guard=SessionGuard(dsn))
        agent.context.build_model_messages=lambda history:[SystemMessage(content='live runtime check'),*history]
        runtime=AgentRuntime(agent)
        restored=None
        binding=None
        try:
            turn=runtime.start('start slow command',session)
            # 等待 PID 文件，而不是仅凭 tool_started 就假定远端已执行。
            for attempt in range(120):
                state=await agent.inspect_state(session)
                binding=state.values.get('sandbox')
                if binding:
                    config={'configurable':{'thread_id':session,'sandbox':binding}}
                    try:
                        result=await manager.filesystem(config,'read',path='cancel_pid')
                        pid=int(result['content'])
                        break
                    except ValueError:
                        pass
                if turn.done: raise AssertionError(f'Turn ended before remote start: {turn.status}')
                await asyncio.sleep(.25)
            else: raise AssertionError('Remote command did not start')
            assert await runtime.cancel(turn.id)
            events=[e async for e in turn.events()]
            assert events[-1].status=='cancelled'
            state=await agent.inspect_state(session)
            assert state.next==() and state.values['sandbox']==binding
            receipt=next(m for m in state.values['messages'] if isinstance(m,ToolMessage) and m.tool_call_id=='slow')
            assert 'may have partially run' in receipt.content
            print('PASS: cancellation closes PostgreSQL checkpoint with truthful tool receipt and retained binding')

            probe=f"from pathlib import Path; p=Path('/proc/{pid}/stat');print(p.exists() and p.read_text().split()[2] != 'Z')"
            for attempt in range(20):
                result=await manager.run(config,['/usr/local/bin/python','-I','-c',probe])
                alive=''.join(item.text for item in result.logs.stdout).strip()
                if alive=='False': break
                await asyncio.sleep(.25)
            else: raise AssertionError('Remote command still running after cancellation')
            result=await manager.filesystem(config,'list',path='/workspace')
            assert 'finished.txt' not in [entry['name'] for entry in result['entries']]
            print('PASS: OpenSandbox command process stopped; its unfinished side effect did not occur')

            await agent.close()
            restored_manager=SandboxManager(settings.sandbox,settings.workspace_path)
            restored=AgentLoop(ScriptedProvider([
                AIMessage(content='',tool_calls=[call('read_file',{'path':'started.txt'},'read')]),AIMessage(content='continued')
            ]),settings.workspace_path,checkpointer=saver,sandbox=restored_manager,session_guard=SessionGuard(dsn))
            restored.context.build_model_messages=agent.context.build_model_messages
            assert await restored.process_direct('continue',session)=='continued'
            assert (await restored.inspect_state(session)).values['sandbox']==binding
            print('PASS: fresh AgentLoop reconnects and starts the next turn with existing sandbox files')
        finally:
            await runtime.close()
            cleanup=restored or agent
            try:
                await cleanup.reset_sandbox(session)
                await saver.adelete_thread(session)
            finally:
                await cleanup.close()
                await agent.close()


if __name__=='__main__': run_async(check())
