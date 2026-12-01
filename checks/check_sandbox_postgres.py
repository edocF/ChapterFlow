"""真实 PostgreSQL + Docker：两个 Python 进程续接同一会话；不调用模型。"""
import json
import subprocess
import sys
import uuid
from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from check_lesson4 import ScriptedProvider, call
from chapterflow.agent.loop import AgentLoop
from chapterflow.config.loader import load_config
from chapterflow.sandbox.manager import SandboxManager, SandboxUnavailable
from chapterflow.session.checkpoint import open_checkpointer, require_postgres_dsn, run_async
from chapterflow.session.lock import SessionGuard


async def worker(action, session):
    settings = load_config()
    dsn = require_postgres_dsn(settings)
    manager = SandboxManager(settings.sandbox, settings.workspace_path)
    async with open_checkpointer(dsn) as saver:
        responses = []
        if action == 'write':
            responses = [AIMessage(content='', tool_calls=[call('write_file', {'path':'memo.txt','content':'跨进程资料'}, 'save')]), AIMessage(content='done')]
        elif action in ('read', 'isolated'):
            responses = [AIMessage(content='',tool_calls=[call('read_file',{'path':'memo.txt'},'load')]), AIMessage(content='done')]
        provider = ScriptedProvider(responses)
        agent = AgentLoop(provider, settings.workspace_path, checkpointer=saver, sandbox=manager, session_guard=SessionGuard(dsn))
        agent.context.build_model_messages = lambda history: [SystemMessage(content='integration check'),*history]
        try:
            if action == 'cleanup':
                await agent.reset_sandbox(session)
                await saver.adelete_thread(session)
                return {}
            if action == 'missing':
                state = await agent.inspect_state(session)
                await manager.destroy(session, state.values['sandbox'])
                try:
                    await agent.process_direct('must fail before model', session)
                except SandboxUnavailable:
                    assert not provider.seen
                else:
                    raise AssertionError('Missing environment was silently replaced')
                await agent.reset_sandbox(session)
                state = await agent.inspect_state(session)
                assert state.values['sandbox'] is None and state.next == ()
                assert len(state.values['messages']) > 1
                return {'missing':'rejected','reset':'cleared'}
            await agent.process_direct(action, session)
            state = await agent.inspect_state(session)
            binding = state.values['sandbox']
            tool = next(m for m in reversed(state.values['messages']) if isinstance(m,ToolMessage))
            if action == 'isolated': assert '跨进程资料' not in tool.content and 'Error' in tool.content
            else: assert 'Error' not in tool.content
            if action == 'read': assert '跨进程资料' in tool.content
            return {'id':binding['id'], 'policy':binding['policy_version']}
        finally:
            await agent.close()


def launch(action, session):
    result = subprocess.run([sys.executable, '-B', __file__, '--worker', action, session], capture_output=True, text=True, encoding='utf-8')
    if result.returncode:
        # 本脚本的堆栈不含连接字符串；不输出配置对象。
        raise AssertionError(result.stderr[-3500:])
    return json.loads(result.stdout.strip().splitlines()[-1])


async def lock_check(session):
    settings = load_config()
    guard = SessionGuard(require_postgres_dsn(settings))
    async with guard.hold(session):
        # 独立数据库连接代表另一个进程；锁由 PostgreSQL 而非 Python 对象共享。
        try:
            async with SessionGuard(require_postgres_dsn(settings)).hold(session):
                raise AssertionError('Concurrent session lock was acquired')
        except RuntimeError as error:
            assert 'already running' in str(error)


def main():
    session = 'integration:' + uuid.uuid4().hex
    other = session + ':other'
    try:
        first = launch('write', session)
        second = launch('read', session)
        assert first == second
        print('PASS: separate Python processes reconnect through PostgreSQL to the same files')
        isolated = launch('isolated', other)
        assert isolated['id'] != first['id']
        print('PASS: another conversation has independent files')
        run_async(lock_check(session))
        print('PASS: PostgreSQL rejects simultaneous execution of the same conversation')
        assert launch('missing', session)['reset'] == 'cleared'
        print('PASS: external deletion fails closed; explicit reset clears binding and retains history')
    finally:
        for target in (session, other): launch('cleanup', target)


if __name__ == '__main__':
    if len(sys.argv) > 1:
        print(json.dumps(run_async(worker(sys.argv[2],sys.argv[3]))))
    else:
        main()
