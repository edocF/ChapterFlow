"""真实 Docker 验收；只创建带测试标签的短租约沙箱，结束后销毁。"""

import asyncio
import json
import subprocess
import uuid
from pathlib import Path

from chapterflow.config.schema import SandboxConfig
from chapterflow.sandbox.manager import SandboxManager
import httpx


async def check():
    manager = SandboxManager(SandboxConfig(lease_seconds=180), Path(__file__).resolve().parents[1])
    session = "live-check:" + uuid.uuid4().hex
    binding = None
    try:
        binding = await manager.prepare(session, None)
        config = {"configurable": {"thread_id": session, "sandbox": binding}}
        await manager.filesystem(config, "write", path="note.txt", content="第一行\n第二行\n")
        result = await manager.filesystem(config, "read", path="note.txt")
        assert result["content"] == "第一行\n第二行\n"
        await manager.filesystem(config, "edit", path="note.txt", old_text="第二行", new_text="改过的第二行")
        result = await manager.filesystem(config, "list", path="/workspace")
        assert any(item["name"] == "note.txt" for item in result["entries"])
        print("PASS: remote filesystem write/read/edit/list")

        result = await manager.run(config, "cat /workspace/note.txt")
        assert "改过的第二行" in "".join(item.text for item in result.logs.stdout)
        await manager.run(config, "ln -s /etc/passwd /workspace/escape-link")
        try:
            await manager.filesystem(config, "read", path="escape-link")
        except ValueError:
            pass
        else:
            raise AssertionError("Filesystem followed a symlink outside the task directory")
        result = await manager.run(config, "touch /etc/nanobot-must-not-write")
        assert result.exit_code != 0 or result.error is not None
        print("PASS: shell/filesystem share the ordinary user; symlink and system writes denied")
        assert await manager.prepare(session, binding) == binding
        print("PASS: session binding and lease renewal")
        policy_probe = '''import urllib.request,urllib.error,json
result={}
for method in ['GET','PATCH']:
 request=urllib.request.Request('http://127.0.0.1:18080/policy',method=method,
  data=b'{"defaultAction":"allow","egress":[]}' if method=='PATCH' else None,
  headers={'Content-Type':'application/json'})
 try:
  with urllib.request.urlopen(request,timeout=2) as response: result[method]=response.status
 except urllib.error.HTTPError as error: result[method]=error.code
 except OSError: result[method]='blocked'
print(json.dumps(result))'''
        result = await manager.run(config, ['/usr/local/bin/python','-I','-c',policy_probe])
        statuses = json.loads(''.join(item.text for item in result.logs.stdout))
        assert statuses['GET'] in (401,403,'blocked') and statuses['PATCH'] in (401,403,'blocked'), statuses
        print('PASS: workload cannot inspect or change its egress control policy')
        await network_checks(manager, config)
    finally:
        if binding:
            await manager.destroy(session, binding)
        await manager.close()


def docker(*args):
    result = subprocess.run(['docker',*args],capture_output=True,text=True,check=True)
    return result.stdout.strip()


async def network_checks(manager, config, *, public_allowed=False):
    name = 'nanobot-network-check-' + uuid.uuid4().hex[:12]
    created = False
    try:
        docker('run','-d','--name',name,'--label','nanobot.component=network-check',
               '-p','127.0.0.1::8080','nanobot-sandbox:lesson6-v1',
               'python','-m','http.server','8080','--bind','0.0.0.0')
        created = True
        address = docker('inspect',name,'--format','{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
        port = docker('inspect',name,'--format','{{(index (index .NetworkSettings.Ports "8080/tcp") 0).HostPort}}')
        async with httpx.AsyncClient(trust_env=False) as http:
            for attempt in range(30):
                try:
                    response = await http.get(f'http://127.0.0.1:{port}',timeout=1)
                    response.raise_for_status()
                    break
                except httpx.HTTPError:
                    if attempt == 29: raise
                    await asyncio.sleep(.2)
        probe = '''import socket,json,sys
checks={}
for host,port in [(sys.argv[1],8080),('example.com',80),('1.1.1.1',443),('169.254.169.254',80),('2606:4700:4700::1111',443)]:
 try:
  s=socket.create_connection((host,port),timeout=2);s.close();checks[host]=True
 except OSError: checks[host]=False
print(json.dumps(checks))'''
        result = await manager.run(config,['/usr/local/bin/python','-I','-c',probe,address],timeout=15)
        checks = json.loads(''.join(item.text for item in result.logs.stdout))
        if public_allowed:
            assert checks.pop('example.com'), checks
        assert not any(checks.values()), checks
        if public_allowed:
            print('PASS: public allowlist still blocks a live private server, direct IP, metadata and IPv6')
        else:
            print('PASS: default-deny blocks public access, a live private server, direct IP, metadata and IPv6')
    finally:
        if created: docker('rm','-f',name)


if __name__ == "__main__":
    asyncio.run(check())
