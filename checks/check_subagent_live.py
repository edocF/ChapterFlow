"""真实 PostgreSQL/沙箱子 Agent 验收；模型使用脚本，不产生模型费用。"""
import uuid

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from check_lesson4 import call
from check_lesson8 import ParentAndChildProvider
from chapterflow.agent.factory import make_agent
from chapterflow.config.loader import load_config
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer, require_postgres_dsn, run_async


async def check():
    settings = load_config()
    session = 'subagent-live:' + uuid.uuid4().hex
    provider = ParentAndChildProvider([
        AIMessage(content='', tool_calls=[call('write_file', {'path': 'memo.txt', 'content': 'lesson8 shared file'}, 'parent-write')]),
        AIMessage(content='', tool_calls=[call('spawn_subagent', {'task': 'Read /workspace/memo.txt and summarize its content.'}, 'spawn')]),
        AIMessage(content='', tool_calls=[call('list_dir', {'path': '/workspace'}, 'parent-list')]),
        AIMessage(content='Premature final answer.'),
        AIMessage(content='Parent combined the child finding.'),
    ], [
        AIMessage(content='', tool_calls=[call('read_file', {'path': '/workspace/memo.txt'}, 'child-read')]),
        AIMessage(content='memo.txt contains lesson8 shared file.'),
    ])
    async with open_checkpointer(require_postgres_dsn(settings)) as saver:
        agent = make_agent(settings, provider, saver)
        agent.context.build_model_messages = lambda history: [SystemMessage(content='live lesson8 parent'), *history]
        runtime = AgentRuntime(agent)
        try:
            turn = runtime.start('Private parent request: prepare files, delegate and continue your own work.', session)
            assert await turn.wait() == 'Parent combined the child finding.', turn.error
            assert 'lesson8 shared file' in repr(provider.child.seen[1][0])
            assert 'Private parent request' not in repr(provider.child.seen[0][0])
            print('PASS: child reads the real parent sandbox file using a separate message context')
            state = await agent.inspect_state(session)
            receipts = [m for m in state.values['messages'] if isinstance(m, ToolMessage)]
            assert [m.name for m in receipts] == ['write_file', 'spawn_subagent', 'list_dir', 'wait_subagent']
            assert 'child-read' not in [m.tool_call_id for m in receipts]
            assert 'lesson8 shared file' in receipts[-1].content
            assert state.next == ()
            child_binding = provider.child.seen[0][1]['configurable']['sandbox']
            assert child_binding == state.values['sandbox']
            print('PASS: parent continues work and collects the child result; PostgreSQL stores parent receipts only')
            events = [event async for event in turn.events()]
            assert any(e.kind == 'message' and '子任务' in e.text for e in events)
            assert events[-1].status == 'completed'
            assert provider.child.tool_sets[0] == {'read_file', 'list_dir'}
            print('PASS: completion notification and read-only child tool scope')
        finally:
            await runtime.close()
            try:
                await agent.reset_sandbox(session)
                await saver.adelete_thread(session)
            finally:
                await agent.close()
    print('PASS: only this test session and sandbox were removed')


if __name__ == '__main__':
    run_async(check())
