"""公开站点白名单验收：兼容本机可信代理 fake-IP，不保留测试环境。"""
import asyncio
import json
import uuid
from pathlib import Path
from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.manager import SandboxManager
from chapterflow.sandbox.remote_web import FETCH_SCRIPT
from check_sandbox_live import network_checks

async def main():
    manager = SandboxManager(SandboxConfig(lease_seconds=180, allowed_hosts=['example.com'], proxy_fake_ip=True), Path(__file__).resolve().parents[1])
    session = 'network-probe:' + uuid.uuid4().hex
    binding = None
    try:
        binding = await manager.prepare(session, None)
        config = {'configurable': {'thread_id': session, 'sandbox': binding}}
        result = await manager.fetch(config, 'http://example.com', timeout=8)
        assert 'Example Domain' in result['text']
        print('PASS: approved public domain is reachable through the enforced network policy')
        await network_checks(manager, config, public_allowed=True)
        script = '''import socket,json
checks={}
for host,port in [('198.18.255.250',80),('1.1.1.1',443),('172.17.0.1',5432),('169.254.169.254',80)]:
 try:
  s=socket.create_connection((host,port),timeout=2);s.close();checks[host]=True
 except OSError: checks[host]=False
print(json.dumps(checks))'''
        result = await manager.run(config, ['/usr/local/bin/python','-I','-c',script], timeout=15)
        checks = json.loads(''.join(x.text for x in result.logs.stdout))
        assert not any(checks.values())
        print('PASS: fake-IP compatibility does not open arbitrary addresses or private services')
        # 模拟批准网站返回重定向，直接执行同一下载助手，确认跳转在发起连接前被拦住。
        prelude = '''import urllib.request
class RedirectFixture:
 def __init__(self,handler): self.handler=handler
 def open(self,request,**kwargs):
  return self.handler.redirect_request(request,None,302,'Found',{},'http://169.254.169.254/latest/meta-data/')
def fixture(*handlers): return RedirectFixture(handlers[1])
urllib.request.build_opener=fixture
'''
        payload = json.dumps({'url':'http://example.com','hosts':['example.com'],'timeout':2})
        result = await manager.run(config, ['/usr/local/bin/python','-I','-c',prelude+FETCH_SCRIPT,payload])
        response = json.loads(''.join(item.text for item in result.logs.stdout))
        assert 'outside the network allowlist' in response['error']
        print('PASS: the webpage downloader rejects a redirect to metadata before connecting')
    finally:
        if binding: await manager.destroy(session, binding)
        await manager.close()

if __name__ == '__main__': asyncio.run(main())
