"""真实 gateway CLI、HTTP/SSE、PostgreSQL 和 Docker 验收；模型用脚本替身。"""
import asyncio
import os
import shlex
import socket
import subprocess
import sys
import threading
import uuid
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from check_lesson4 import ScriptedProvider, call
from chapterflow.agent.factory import make_agent
from chapterflow.config.loader import load_config
from chapterflow.session.checkpoint import open_checkpointer, require_postgres_dsn, run_async


def server_worker(port, session):
    import uvicorn
    import chapterflow.api.app as api_module
    from chapterflow.cli import commands

    script="import os,time;open('/workspace/api_pid','w').write(str(os.getpid()));open('/workspace/before.txt','w').write('before');time.sleep(120);open('/workspace/after.txt','w').write('must-not-write')"
    provider=ScriptedProvider([
        AIMessage(content='',tool_calls=[call('exec',{'command':'python -I -c '+shlex.quote(script)},'slow')]),
        AIMessage(content='',tool_calls=[call('read_file',{'path':'before.txt'},'read')]),
        AIMessage(content='continued'),
    ])
    original_factory=api_module.create_app
    original_server=uvicorn.Server
    holder={}
    def app_factory(**kwargs):
        app=original_factory(**kwargs)
        @app.post('/__test__/shutdown')
        async def shutdown():
            holder['server'].should_exit=True
            return {'stopping':True}
        return app
    def server_factory(config):
        holder['server']=original_server(config)
        return holder['server']

    async def cleanup():
        config=load_config()
        async with open_checkpointer(require_postgres_dsn(config)) as saver:
            agent=make_agent(config,None,saver)
            try:
                await agent.reset_sandbox(session)
                await saver.adelete_thread(session)
            finally:
                await agent.close()

    try:
        with patch.object(api_module,'create_app',app_factory), patch.object(uvicorn,'Server',server_factory), \
             patch('chapterflow.agent.factory.make_provider',return_value=provider), \
             patch('chapterflow.agent.context.ContextBuilder.build_model_messages',lambda self,history:[SystemMessage(content='API live check'),*history]), \
             patch('chapterflow.tracing.init_langfuse'),patch('chapterflow.tracing.flush_langfuse'):
            commands.app(args=['gateway','--port',str(port)])
    finally:
        run_async(cleanup())


async def exercise(base, session):
    async with httpx.AsyncClient(base_url=base,trust_env=False,timeout=30) as client:
        for attempt in range(120):
            try:
                if (await client.get('/health')).status_code==200: break
            except httpx.TransportError:
                pass
            await asyncio.sleep(.25)
        else: raise AssertionError('Gateway did not become healthy')
        self_docs=await client.get('/openapi.json')
        assert '/turns' in self_docs.json()['paths']
        response=await client.post('/turns',json={'session_key':session,'message':'start'})
        assert response.status_code==202,response.text
        first=response.json()
        async with client.stream('GET',first['events_url']) as stream:
            assert stream.status_code==200
            async for line in stream.aiter_lines():
                if line=='event: tool_started': break
                if line=='event: turn_finished': raise AssertionError('Turn finished before tool started')
        assert (await client.get(first['result_url'])).json()['status']=='running'
        print('PASS: actual gateway CLI and HTTP start; SSE disconnect leaves the task running')

        settings=load_config()
        async with open_checkpointer(require_postgres_dsn(settings)) as saver:
            inspector=make_agent(settings,None,saver)
            binding=None
            try:
                # 验证远端确实已经启动，再取消，不只依据开始调用工具的界面通知。
                for attempt in range(120):
                    state=await inspector.inspect_state(session)
                    binding=state.values.get('sandbox')
                    if binding:
                        await inspector.sandbox.prepare(session,binding)
                        config={'configurable':{'thread_id':session,'sandbox':binding}}
                        try:
                            pid=int((await inspector.sandbox.filesystem(config,'read',path='api_pid'))['content'])
                            break
                        except ValueError:
                            pass
                    assert (await client.get(first['result_url'])).json()['status']=='running'
                    await asyncio.sleep(.25)
                else: raise AssertionError('Remote command did not start')

                async with client.stream('GET',first['events_url'],headers={'Last-Event-ID':'0'}) as stream:
                    seen=[]
                    iterator=stream.aiter_lines()
                    async for line in iterator:
                        seen.append(line)
                        if line=='event: tool_started': break
                    assert 'event: turn_started' not in seen
                    busy=await client.post('/turns',json={'session_key':session,'message':'duplicate'})
                    assert busy.status_code==409
                    cancelled=await client.post(first['cancel_url'])
                    assert cancelled.status_code==200,cancelled.text
                    assert cancelled.json()['turn']['status']=='cancelled'
                    async for line in iterator:
                        seen.append(line)
                    assert 'event: turn_finished' in seen
                print('PASS: SSE reconnect replays by cursor; independent HTTP cancel completes the event stream')

                state=await inspector.inspect_state(session)
                assert state.next==() and state.values['sandbox']==binding
                receipt=next(m for m in state.values['messages'] if isinstance(m,ToolMessage) and m.tool_call_id=='slow')
                assert 'may have partially run' in receipt.content
                probe=f"from pathlib import Path; p=Path('/proc/{pid}/stat');print(p.exists() and p.read_text().split()[2]!='Z')"
                result=await inspector.sandbox.run(config,['python','-I','-c',probe])
                assert ''.join(item.text for item in result.logs.stdout).strip()=='False'
                print('PASS: real PostgreSQL cancellation receipt and remote process termination')

                next_turn=await client.post('/turns',json={'session_key':session,'message':'continue'})
                assert next_turn.status_code==202,next_turn.text
                second=next_turn.json()
                for attempt in range(120):
                    outcome=(await client.get(second['result_url'])).json()
                    if outcome['status']!='running': break
                    await asyncio.sleep(.25)
                assert outcome['status']=='completed' and outcome['result']=='continued',outcome
                state=await inspector.inspect_state(session)
                assert state.values['sandbox']==binding
                read_result=next(m.content for m in reversed(state.values['messages']) if isinstance(m,ToolMessage) and m.tool_call_id=='read')
                assert 'before' in read_result and 'Error' not in read_result
                print('PASS: next HTTP turn keeps the same conversation, sandbox and files')
            finally:
                await inspector.close()


def main():
    session='api-live:'+uuid.uuid4().hex
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        port=listener.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    process=subprocess.Popen([sys.executable,'-u','-B',__file__,'--server-worker',str(port),session],
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf-8',
                             env={**os.environ,'PYTHONIOENCODING':'utf-8'})
    output=[]
    def read_output():
        for line in process.stdout:
            output.append(line)
            del output[:-50]
    reader=threading.Thread(target=read_output,daemon=True)
    reader.start()
    try:
        run_async(exercise(base,session))
    finally:
        try:
            with httpx.Client(trust_env=False,timeout=3) as client:
                client.post(base+'/__test__/shutdown')
            assert process.wait(timeout=30)==0, ''.join(output)[-3000:]
        finally:
            if process.poll() is None:
                process.kill();process.wait(timeout=5)
            reader.join(timeout=2)
            process.stdout.close()
    print('PASS: graceful HTTP shutdown closes resources and removes only the test session')


if __name__=='__main__':
    if sys.argv[1:2]==['--server-worker']: server_worker(int(sys.argv[2]),sys.argv[3])
    else: main()
