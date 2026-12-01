"""工具接口检查：后端用内存替身，不读写宿主任务文件。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from chapterflow.agent.context import ContextBuilder
from chapterflow.agent.tools.context import ReadContextTool
from chapterflow.agent.tools.filesystem import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool
from chapterflow.agent.tools.shell import ExecTool
from chapterflow.agent.tools.web import WebFetchTool
from chapterflow.agent.loop import AgentLoop
from chapterflow.config.schema import ToolsConfig
from chapterflow.sandbox.policy import normalize_task_path


class ToolBackend:
    def __init__(self):
        self.files = {}
        self.calls = []

    async def filesystem(self, config, operation, **args):
        self.calls.append((config, operation, args))
        path = normalize_task_path(args['path'])
        if operation == 'write':
            self.files[path] = args['content']
            return {'written': len(args['content'])}
        if operation == 'read':
            return {'content': self.files[path]}
        if operation == 'list':
            return {'entries': [{'name': Path(name).name, 'type': 'file'} for name in self.files], 'truncated': False}
        if operation == 'edit':
            text = self.files[path]
            if text.count(args['old_text']) != 1:
                raise ValueError('old_text must match exactly once')
            text = text.replace(args['old_text'], args['new_text'], 1)
            self.files[path] = text
            return {'line': 2, 'added': 1, 'removed': 1, 'snippet_start': 1, 'snippet': text.splitlines()}

    async def run(self, config, command, working_dir=None, **kwargs):
        self.calls.append((config, command, working_dir))
        return SimpleNamespace(exit_code=7, error=None,
                               logs=SimpleNamespace(stdout=[SimpleNamespace(text='x'*2000)], stderr=[]))

    async def fetch(self, config, url, **kwargs):
        return self.page


class ToolChecks(unittest.IsolatedAsyncioTestCase):
    async def test_filesystem_tools_share_backend_and_preserve_results(self):
        backend = ToolBackend()
        config = {'configurable': {'thread_id': 'test:a', 'sandbox': {'id': 'fake'}}}
        result = await WriteFileTool(manager=backend).ainvoke({'path':'note.txt','content':'甲\n乙\n'}, config)
        self.assertIn('Successfully', result)
        result = await ReadFileTool(manager=backend).ainvoke({'path':'note.txt','offset':2,'limit':1}, config)
        self.assertIn('2| 乙', result)
        result = await EditFileTool(manager=backend).ainvoke({'path':'note.txt','old_text':'乙','new_text':'丙'}, config)
        self.assertIn('丙', result)
        result = await ListDirTool(manager=backend).ainvoke({'path':'/workspace'}, config)
        self.assertIn('note.txt', result)
        self.assertTrue(all(call[0]['configurable']['thread_id'] == 'test:a' for call in backend.calls))

    async def test_exec_uses_remote_exit_code_and_budget(self):
        tool = ExecTool(manager=ToolBackend(), max_output_chars=300)
        result = await tool.ainvoke({'command':'a remote command'})
        self.assertIn('Exit code: 7', result)
        self.assertIn('truncated', result)
        self.assertLessEqual(len(result), 300)

    async def test_context_is_readonly_whitelist_and_prompt_locations_match(self):
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            skill = workspace/'skills'/'example'; skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('---\nname: example\ndescription: Example skill\n---\n技能正文',encoding='utf-8')
            (workspace/'private.txt').write_text('must-not-read',encoding='utf-8')
            tool = ReadContextTool(workspace=workspace)
            result = await tool.ainvoke({'path':'context://skills/example/SKILL.md'})
            self.assertIn('技能正文', result)
            for path in ('context://skills/example/../../private.txt', str(workspace/'private.txt'), 'context://memory/../private.txt'):
                self.assertTrue((await tool.ainvoke({'path':path})).startswith('Error'))
            prompt = ContextBuilder(workspace).build_system_prompt()
            self.assertIn('context://skills/example/SKILL.md', prompt)
            self.assertIn('read_context', prompt)
            self.assertIn('<workspace>/workspace</workspace>', ContextBuilder(workspace).build_environment_context())

    async def test_web_parser_keeps_html_json_and_output_budget(self):
        backend = ToolBackend()
        backend.page = {'url':'https://example.org','content_type':'text/html','text':'<html><title>标题</title><body><article><p>中文正文</p></article></body></html>'}
        tool = WebFetchTool(manager=backend)
        self.assertIn('中文正文',await tool.ainvoke({'url':'https://example.org'}))
        backend.page = {'url':'https://example.org','content_type':'application/json','text':'{"内容":"中文"}'}
        self.assertIn('中文',await tool.ainvoke({'url':'https://example.org'}))
        backend.page = {'url':'https://example.org','content_type':'text/plain','text':'x'*1000}
        result=await tool.ainvoke({'url':'https://example.org','max_chars':300})
        self.assertLessEqual(len(result),300)
        self.assertIn('truncated',result)

    def test_registration_keeps_sandbox_tools_and_ignores_removed_search_config(self):
        with tempfile.TemporaryDirectory() as temp:
            provider=Mock();provider.get_default_model.return_value='offline'
            # 已有用户配置可能仍有旧 search 字段，不能使已删除的工具重新出现。
            config=ToolsConfig.model_validate({'web':{'search':{'enabled':True,'api_key':'test-key'}}})
            manager=ToolBackend()
            agent=AgentLoop(provider,Path(temp),tools_config=config,sandbox=manager)
            self.assertFalse(agent.tools.has('web_search'))
            for name in ('exec','read_file','write_file','edit_file','list_dir','web_fetch'):
                self.assertIs(agent.tools.get(name).manager,manager)
            self.assertTrue(agent.tools.has('read_context'))

    def test_old_remote_prompt_falls_back_when_tool_contract_is_missing(self):
        from chapterflow.prompts import load_prompt
        remote=SimpleNamespace(prompt='Use read_file on host memory',version=9)
        with patch('chapterflow.prompts.get_langfuse_client',return_value=Mock()),patch('chapterflow.prompts._fetch',return_value=remote):
            prompt=load_prompt('memory-instructions',required_variables=('context_read_tool',))
        self.assertIsNone(prompt.version)
        self.assertIn('{{context_read_tool}}',prompt.template)


if __name__ == '__main__':
    unittest.main(verbosity=2)
