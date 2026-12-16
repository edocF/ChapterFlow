"""会话沙箱：绑定、查重、租约和受控执行；不做宿主执行回退。"""

import asyncio
import hashlib
import json
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from opensandbox.exceptions.sandbox import SandboxApiException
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
    def __init__(self, settings: SandboxConfig, workspace: Path, *, gateway=None, storage_root: Path | None = None):
        self.settings = settings
        self.workspace = workspace.expanduser().resolve()
        validate_allowed_hosts(settings.allowed_hosts)
        self.version = policy_version(settings)
        self.project = hashlib.sha256(str(workspace.expanduser().resolve()).encode()).hexdigest()[
            :16
        ]
        self.gateway = gateway or OpenSandboxGateway(settings)
        self._clients = {}
        self.storage_root = storage_root
        self._file_revisions = {}

    def book(self, session_key):
        if not session_key.startswith("livingbook:"):
            return None
        if self.storage_root is None:
            raise ValueError("Livingbook sessions require a configured storage root")
        from chapterflow.livingbook.workspace import BookWorkspace

        book = BookWorkspace(self.storage_root, session_key.removeprefix("livingbook:"))
        book._manifest()  # Identity checks must not depend on the author files being valid.
        return book

    def volumes(self, session_key):
        from chapterflow.sandbox.mounts import book_volumes, host_storage_path, resource_volumes

        book = self.book(session_key)
        volumes = book_volumes(book, host_storage_path(book.root, self.settings.host_storage_root)) if book else []
        return volumes + resource_volumes(self.workspace)

    def is_prepared(self, binding):
        return bool(binding and binding.get("id") in self._clients)

    def metadata(self, session_key, *, include_mounts=True):
        values = {
            "nanobot.project": self.project,
            "nanobot.session": hashlib.sha256(session_key.encode()).hexdigest()[:24],
        }
        if include_mounts:
            mounts = [v.model_dump(by_alias=True) for v in self.volumes(session_key)]
            values["chapterflow.mounts"] = hashlib.sha256(json.dumps(mounts, sort_keys=True).encode()).hexdigest()[:24]
        return values

    def _validate(self, session_key, info, binding=None, *, strict=True):
        expected = self.metadata(session_key, include_mounts=strict)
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
            (self.workspace / "memory").mkdir(parents=True, exist_ok=True)
            if binding:
                labels = self.metadata(session_key)
                if binding.get("session_tag") != labels["nanobot.session"]:
                    raise SandboxUnavailable("Sandbox binding belongs to another session")
                try:
                    client = self._clients.get(binding["id"]) or await self.gateway.connect(binding["id"])
                    info = await client.get_info()
                except SandboxApiException as error:
                    # A book survives container expiry on its host mount. Plain sessions do not.
                    if not (
                        error.status_code == 404 and error.error.code == "DOCKER::SANDBOX_NOT_FOUND"
                        and session_key.startswith("livingbook:")
                        and binding.get("policy_version") == self.version
                        and binding.get("mount_version") == labels["chapterflow.mounts"]
                    ):
                        raise
                    self._clients.pop(binding["id"], None)
                    if client is not None:
                        await client.close()
                        client = None
                    # Reuse normal discovery and all policy/mount checks, without resetting the turn.
                    return await self.prepare(session_key, None)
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
                    options: dict[str, Any] = {"metadata": {**self.metadata(session_key), "nanobot.policy": self.version}}
                    volumes = self.volumes(session_key)
                    if volumes:
                        options["volumes"] = volumes
                    client = await self.gateway.create(**options)
                    created = True
                info = await client.get_info()
            self._validate(session_key, info, binding)
            await self.gateway.verify(client)
            await self.gateway.verify_mounts(client, self.volumes(session_key))
            await client.renew(timedelta(seconds=self.settings.lease_seconds))
            self._clients[client.id] = client
            result = {
                "id": client.id,
                "policy_version": self.version,
                "session_tag": self.metadata(session_key)["nanobot.session"],
            }
            result["mount_version"] = self.metadata(session_key)["chapterflow.mounts"]
            return result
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
        if binding.get("mount_version") != self.metadata(session)["chapterflow.mounts"]:
            raise SandboxUnavailable("Sandbox mounts changed; reset the sandbox before continuing")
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
            arguments["path"] = normalize_task_path(arguments["path"], read_only=operation in {"read", "list"})
        session = (config or {}).get("configurable", {}).get("thread_id", "")
        key = (session, arguments.get("path"))
        path = arguments.get("path", "")
        managed = session.startswith("livingbook:") and path.startswith("/workspace/")
        if managed and key in self._file_revisions and operation in {"write", "edit", "preview_edit"}:
            arguments["check_revision"] = True
            arguments["expected_revision"] = self._file_revisions[key]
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
        if managed and "revision" in response and (config or {}).get("metadata", {}).get("agent_role") != "subagent":
            self._file_revisions[key] = response["revision"]
        return response

    async def destroy(self, session_key, binding):
        try:
            infos = (
                [await self.gateway.info(binding["id"])]
                if binding
                else await self.gateway.find(self.metadata(session_key, include_mounts=False))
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
