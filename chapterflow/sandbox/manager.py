"""会话沙箱：绑定、查重、租约和受控执行；不做宿主执行回退。"""

import asyncio
import hashlib
import json
import time
from datetime import timedelta
from pathlib import Path

from opensandbox.models.execd import ExecutionHandlers, OutputMessage, RunCommandOpts

from chapterflow.config.schema import SandboxConfig
from chapterflow.errors import UserFacingError
from chapterflow.sandbox.gateway import OpenSandboxGateway
from chapterflow.sandbox.policy import (
    normalize_task_path,
    policy_version,
    validate_allowed_hosts,
    validate_fetch_url,
)


class SandboxUnavailable(UserFacingError):
    pass


class SandboxManager:
    def __init__(self, settings: SandboxConfig, workspace: Path, *, gateway=None):
        self.settings = settings
        validate_allowed_hosts(settings.allowed_hosts)
        self.version = policy_version(settings)
        self.project = hashlib.sha256(str(workspace.expanduser().resolve()).encode()).hexdigest()[
            :16
        ]
        self.gateway = gateway or OpenSandboxGateway(settings)
        self._clients = {}

    def metadata(self, session_key):
        return {
            "nanobot.project": self.project,
            "nanobot.session": hashlib.sha256(session_key.encode()).hexdigest()[:24],
        }

    def _validate(self, session_key, info, binding=None, *, strict=True):
        expected = self.metadata(session_key)
        if any((info.metadata or {}).get(k) != v for k, v in expected.items()):
            raise SandboxUnavailable("Sandbox belongs to another session; refusing access")
        if strict and (
            (info.metadata or {}).get("nanobot.policy") != self.version
            or (binding and binding.get("policy_version") != self.version)
        ):
            raise SandboxUnavailable(
                "Sandbox policy changed; explicitly reset the execution environment"
            )
        if strict and info.status.state != "Running":
            raise SandboxUnavailable(
                "Sandbox is no longer running; explicitly reset the execution environment"
            )

    async def prepare(self, session_key, binding):
        client = None
        created = False
        try:
            if binding:
                if binding.get("session_tag") != self.metadata(session_key)["nanobot.session"]:
                    raise SandboxUnavailable("Sandbox binding belongs to another session")
                client = self._clients.get(binding["id"]) or await self.gateway.connect(
                    binding["id"]
                )
            else:
                matches = await self.gateway.find(self.metadata(session_key))
                if len(matches) > 1:
                    raise SandboxUnavailable(
                        "Multiple sandboxes match this session; inspect before continuing"
                    )
                if matches:
                    self._validate(session_key, matches[0])
                    client = await self.gateway.connect(matches[0].id)
                else:
                    client = await self.gateway.create(
                        metadata={**self.metadata(session_key), "nanobot.policy": self.version}
                    )
                    created = True
            self._validate(session_key, await client.get_info(), binding)
            await self.gateway.verify(client)
            await client.renew(timedelta(seconds=self.settings.lease_seconds))
            self._clients[client.id] = client
            return {
                "id": client.id,
                "policy_version": self.version,
                "session_tag": self.metadata(session_key)["nanobot.session"],
            }
        except BaseException as error:
            if client is not None and client.id not in self._clients:
                try:
                    await client.destroy() if created else await client.close()
                except Exception:
                    pass
            if isinstance(error, (KeyboardInterrupt, asyncio.CancelledError)):
                raise
            if isinstance(error, SandboxUnavailable):
                raise
            raise SandboxUnavailable(
                "Sandbox unavailable or policy verification failed; inspect the service and reset explicitly if expired "
                f"({type(error).__name__})"
            ) from None

    def _client(self, config):
        values = (config or {}).get("configurable", {})
        session = values.get("thread_id")
        binding = values.get("sandbox")
        if not session or not binding:
            raise SandboxUnavailable("Sandbox is not prepared for this tool call")
        if (
            binding.get("session_tag") != self.metadata(session)["nanobot.session"]
            or binding.get("policy_version") != self.version
        ):
            raise SandboxUnavailable("Sandbox binding is not valid for this session and policy")
        client = self._clients.get(binding["id"])
        if client is None:
            raise SandboxUnavailable(
                "Sandbox client is disconnected; prepare the session before executing"
            )
        return client

    async def run(self, config, command, working_dir=None, *, timeout=60, output_limit=524288):  # noqa: ASYNC109 -- forwarded to remote execution
        client = self._client(config)
        streams = {"stdout": [], "stderr": []}
        remaining = output_limit
        truncated = False
        execution_id = None
        completed = False

        async def capture(kind, message):
            nonlocal remaining, truncated
            text = message.text[:remaining]
            if text:
                streams[kind].append(message.model_copy(update={"text": text}))
            remaining -= len(text)
            truncated = truncated or len(text) < len(message.text)

        async def stdout(message):
            await capture("stdout", message)

        async def stderr(message):
            await capture("stderr", message)

        async def initialized(value):
            nonlocal execution_id
            execution_id = value if isinstance(value, str) else getattr(value, "id", None)

        async def renew():
            while True:
                await asyncio.sleep(min(60, self.settings.lease_seconds / 3))
                await client.renew(timedelta(seconds=self.settings.lease_seconds))

        task = asyncio.create_task(
            client.commands.run(
                command,
                opts=RunCommandOpts(
                    working_directory=normalize_task_path(working_dir or "/workspace"),
                    timeout=timedelta(seconds=timeout),
                ),
                handlers=ExecutionHandlers(
                    on_stdout=stdout, on_stderr=stderr, on_init=initialized, skip_accumulation=True
                ),
            )
        )
        heartbeat = asyncio.create_task(renew())
        try:
            done, _ = await asyncio.wait((task, heartbeat), return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                await heartbeat
                raise SandboxUnavailable("Sandbox lease renewal stopped unexpectedly")
            result = await task
            completed = True
            result.logs.stdout = streams["stdout"]
            result.logs.stderr = streams["stderr"]
            if truncated:
                result.logs.stderr.append(
                    OutputMessage(
                        text="[Output truncated; narrow the command.]",
                        timestamp=int(time.time() * 1000),
                    )
                )
            return result
        finally:
            if not completed and execution_id:
                try:
                    await asyncio.wait_for(client.commands.interrupt(execution_id), timeout=5)
                except Exception:
                    pass
            task.cancel()
            heartbeat.cancel()
            await asyncio.gather(task, heartbeat, return_exceptions=True)

    async def filesystem(self, config, operation, **arguments):
        from chapterflow.sandbox.remote_files import FILE_SCRIPT

        if "path" in arguments:
            arguments["path"] = normalize_task_path(arguments["path"])
        payload = json.dumps({"operation": operation, **arguments}, ensure_ascii=False)
        if len(payload.encode("utf-8")) > 64_000:
            raise ValueError("Filesystem input exceeds 64 KiB; split the operation")
        result = await self.run(
            config,
            ["/usr/local/bin/python", "-I", "-c", FILE_SCRIPT, payload],
            output_limit=2_000_000,
        )
        if result.error is not None:
            raise SandboxUnavailable("Sandbox filesystem command failed")
        try:
            response = json.loads("".join(item.text for item in result.logs.stdout))
        except (ValueError, TypeError):
            raise SandboxUnavailable("Invalid sandbox filesystem response") from None
        if "error" in response:
            raise ValueError(response["error"])
        return response

    async def destroy(self, session_key, binding):
        try:
            infos = (
                [await self.gateway.info(binding["id"])]
                if binding
                else await self.gateway.find(self.metadata(session_key))
            )
            for info in infos:
                self._validate(session_key, info, strict=False)
                await self.gateway.kill(info.id)
                client = self._clients.pop(info.id, None)
                if client is not None:
                    await client.close()
        except Exception as error:
            code = str(getattr(getattr(error, "error", None), "code", ""))
            if "NOT_FOUND" not in code:
                if isinstance(error, SandboxUnavailable):
                    raise
                raise SandboxUnavailable(
                    f"Cannot destroy sandbox ({type(error).__name__})"
                ) from None

    async def fetch(self, config, url, *, timeout=20):  # noqa: ASYNC109 -- forwarded to remote execution
        from chapterflow.sandbox.remote_web import FETCH_SCRIPT

        validate_fetch_url(url, self.settings.allowed_hosts)
        payload = json.dumps(
            {
                "url": url,
                "hosts": validate_allowed_hosts(self.settings.allowed_hosts),
                "timeout": timeout,
            }
        )
        result = await self.run(
            config,
            ["/usr/local/bin/python", "-I", "-c", FETCH_SCRIPT, payload],
            timeout=timeout + 5,
            output_limit=4_000_000,
        )
        if result.error is not None:
            raise SandboxUnavailable("Sandbox webpage download failed")
        response = json.loads("".join(item.text for item in result.logs.stdout))
        if "error" in response:
            raise ValueError(response["error"])
        return response

    async def close(self):
        clients, self._clients = self._clients, {}
        await asyncio.gather(
            *(client.close() for client in clients.values()), return_exceptions=True
        )
        await self.gateway.close()
