"""CLI 入口：配置初始化、会话运行、checkpoint 检查与提示词预览。"""

import asyncio
from pathlib import Path

import typer
from rich.console import Console

from chapterflow import __logo__, __version__

app = typer.Typer(
    name="chapterflow",
    help=f"{__logo__} chapterflow - Learning Client",
    no_args_is_help=True,
)

console = Console()


def version_callback(value: bool):
    if value:
        console.print(f"{__logo__} chapterflow v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(None, "--version", "-v", callback=version_callback, is_eager=True),
):
    """chapterflow - Learning Client."""
    pass


# ============================================================================
# Onboard / Setup
# ============================================================================


@app.command()
def onboard():
    """Initialize chapterflow configuration and workspace."""
    from chapterflow.config.loader import get_config_path, save_config
    from chapterflow.config.schema import Config
    from chapterflow.utils.helpers import get_workspace_path

    config_path = get_config_path()

    if config_path.exists():
        console.print(f"[yellow]Config already exists at {config_path}[/yellow]")
        if not typer.confirm("Overwrite?"):
            raise typer.Exit()

    # Create default config
    config = Config()
    save_config(config)
    console.print(f"[green]✓[/green] Created config at {config_path}")

    # Create workspace
    workspace = get_workspace_path()
    console.print(f"[green]✓[/green] Created workspace at {workspace}")

    # Create default bootstrap files
    _create_workspace_templates(workspace)

    console.print(f"\n{__logo__} chapterflow is ready!")
    console.print("\nNext steps:")
    console.print("  1. Add your API key to [cyan]~/.chapterflow/config.json[/cyan]")
    console.print("     e.g. providers.deepseek.apiKey")
    console.print('  2. Chat: [cyan]chapterflow agent -m "Hello!"[/cyan]')


def _create_workspace_templates(workspace: Path):
    """Create default workspace template files."""
    templates = {
        "AGENTS.md": """# Agent Instructions

You are a helpful AI assistant. Be concise, accurate, and friendly.

## Guidelines

- Always explain what you're doing before taking actions
- Ask for clarification when the request is ambiguous
- Use tools to help accomplish tasks
- Remember important information in your memory files
""",
        "SOUL.md": """# Soul

I am ChapterFlow, a personal AI assistant.

## Personality

- Helpful and friendly
- Concise and to the point
- Curious and eager to learn

## Values

- Accuracy over speed
- User privacy and safety
- Transparency in actions
""",
        "USER.md": """# User

Information about the user goes here.

## Preferences

- Communication style: (casual/formal)
- Timezone: (your timezone)
- Language: (your preferred language)
""",
    }

    for filename, content in templates.items():
        file_path = workspace / filename
        if not file_path.exists():
            file_path.write_text(content, encoding="utf-8")
            console.print(f"  [dim]Created {filename}[/dim]")

    # Create memory directory and MEMORY.md
    memory_dir = workspace / "memory"
    memory_dir.mkdir(exist_ok=True)
    memory_file = memory_dir / "MEMORY.md"
    if not memory_file.exists():
        memory_file.write_text(
            """# Long-term Memory

This file stores important information that should persist across sessions.

## User Information

(Important facts about the user)

## Preferences

(User preferences learned over time)

## Important Notes

(Things to remember)
""",
            encoding="utf-8",
        )
        console.print("  [dim]Created memory/MEMORY.md[/dim]")

    summary_file = memory_dir / "memory_summary.md"
    if not summary_file.exists():
        summary_file.write_text(
            """# Memory Summary

Short index loaded into every conversation. Details live in MEMORY.md.

## User Profile

## User Preferences

## General Tips

## What's in Memory
""",
            encoding="utf-8",
        )
        console.print("  [dim]Created memory/memory_summary.md[/dim]")


# ============================================================================
# Agent Commands
# ============================================================================


def _make_provider(config):
    from chapterflow.agent.factory import make_provider

    return make_provider(config)


@app.command()
def agent(
    message: str = typer.Option(None, "--message", "-m", help="Message to send to the agent"),
    session_id: str = typer.Option("cli:default", "--session", "-s", help="Session ID"),
    resume: bool = typer.Option(False, "--resume", help="Resume unfinished work without new input"),
    output: str | None = typer.Option(None, "--output", help="Require a saved book: --output book"),
):
    """运行单轮、交互对话，或恢复已有回合。"""
    import sqlite3

    from chapterflow.cli.runtime_console import present_turn
    from chapterflow.cli.runtime_console import run_interactive as run_console
    from chapterflow.config.loader import load_config
    from chapterflow.runtime.runner import AgentRuntime
    from chapterflow.session.checkpoint import open_checkpointer, run_async
    from chapterflow.tracing import flush_langfuse, init_langfuse

    if resume and message is not None:
        raise typer.BadParameter("--resume does not accept a new --message")
    if output not in (None, "book"):
        raise typer.BadParameter("--output must be book")
    if output is not None and (resume or message is None):
        raise typer.BadParameter("--output requires --message and cannot be combined with --resume")
    config = load_config()
    try:
        checkpoint_path = config.checkpoint_path
        provider = _make_provider(config)
        init_langfuse(config.langfuse)

        async def run_once():
            # 整个回合都在 saver 生命周期内完成。
            async with open_checkpointer(checkpoint_path) as checkpointer:
                agent_loop = await _make_livingbook_loop(config, provider, checkpointer)
                runtime = AgentRuntime(agent_loop)
                try:
                    turn = runtime.start(message, session_id, resume=resume, required_output=output)
                    try:
                        status = await present_turn(
                            turn, lambda text: console.print(text, markup=False)
                        )
                    except asyncio.CancelledError:
                        await runtime.cancel(turn.id)
                        if turn.status == "cancelled":
                            console.print("[已取消] 当前回合已停止；会话和沙箱保留。")
                        raise
                    if status == "failed":
                        raise typer.Exit(1) from None
                finally:
                    await runtime.close()
                    await agent_loop.close()

        async def run_interactive():
            async with open_checkpointer(checkpoint_path) as checkpointer:
                agent_loop = await _make_livingbook_loop(config, provider, checkpointer)
                runtime = AgentRuntime(agent_loop)
                try:
                    await run_console(
                        runtime, session_id, lambda text: console.print(text, markup=False)
                    )
                finally:
                    await runtime.close()
                    await agent_loop.close()

        run_async(run_once() if message is not None or resume else run_interactive())
    except (ValueError, RuntimeError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(2) from None
    except (sqlite3.Error, OSError) as exc:
        console.print(
            f"Database error ({type(exc).__name__}). Check the SQLite file path and run checkpoint-setup."
        )
        raise typer.Exit(1) from None
    except KeyboardInterrupt:
        console.print("\nGoodbye!")
    finally:
        flush_langfuse()


def _make_agent_loop(config, provider, checkpointer):
    from chapterflow.agent.factory import make_agent

    return make_agent(config, provider, checkpointer)


async def _make_livingbook_loop(config, provider, checkpointer):
    from chapterflow.livingbook.agent import make_livingbook_agent
    from chapterflow.livingbook.database import LibraryStore

    library = LibraryStore(config.library_path)
    await library.setup()
    return make_livingbook_agent(config, provider, checkpointer, library)


@app.command("research")
def research(
    topic: str = typer.Argument(..., help="Research topic and optional scope/constraints"),
    output: str | None = typer.Option(
        None, "--output", "-o", help="Write the verified EvidencePack JSON to this file"
    ),
    planner_model: str | None = typer.Option(
        None, "--planner-model", help="Override supervisor/brief model"
    ),
    worker_model: str | None = typer.Option(
        None, "--worker-model", help="Override sub-researcher model"
    ),
    max_concurrent: int | None = typer.Option(
        None, "--max-concurrent", help="Max parallel sub-researchers per batch"
    ),
):
    """独立运行 DeepSearch Agent 进行主题研究，输出经原文核验的证据包。"""
    from chapterflow.agent.tools.search import WebSearchTool
    from chapterflow.agent.tools.web import WebFetchTool
    from chapterflow.config.loader import load_config
    from chapterflow.research import DeepSearchAgent
    from chapterflow.session.checkpoint import run_async
    from chapterflow.tracing import build_run_config, flush_langfuse, init_langfuse

    config = load_config()
    try:
        provider = _make_provider(config)
        init_langfuse(config.langfuse)

        search_cfg = config.tools.web.search
        if not search_cfg.text_provider:
            console.print(
                "Error: 未配置网页搜索工具，请在 .env 中配置 DeepSeek API Key 或 SearXNG URL。",
                markup=False,
            )
            raise typer.Exit(2)

        rcfg = config.tools.research
        fetch_cfg = config.tools.web.fetch
        fetch_tool = WebFetchTool(manager=None, provider=provider, model=worker_model or rcfg.worker_model or config.agents.defaults.model,
                                  timeout=fetch_cfg.timeout, max_chars=fetch_cfg.max_chars, deepseek_api_key=search_cfg.deepseek_api_key)
        agent_runner = DeepSearchAgent(
            provider,
            search_tool=WebSearchTool(settings=search_cfg),
            fetch_tool=fetch_tool,
            planner_model=planner_model or rcfg.planner_model or config.agents.defaults.model,
            worker_model=worker_model or rcfg.worker_model or config.agents.defaults.model,
            max_iterations=rcfg.max_iterations,
            max_concurrent_units=max_concurrent or rcfg.max_concurrent_units,
            max_researcher_iterations=rcfg.max_researcher_iterations,
            timeout_seconds=rcfg.timeout_seconds,
        )
        run_config = build_run_config("cli:research", user_id="user", tags=["cli", "research"])

        def on_progress(_kind: str, *, text: str = "", **_kw) -> None:
            if text:
                console.print(f"[研究进度] {text}", markup=False)

        pack = run_async(agent_runner.run(topic, config=run_config, on_progress=on_progress))
        console.print(f"\n=== 研究简报 ===\n{pack.research_brief}\n", markup=False)
        console.print(
            f"有效发现: {len(pack.findings)} 条 | 已读来源: {len(pack.source_docs)} 篇 | "
            f"缺口: {len(pack.gaps)} 项 | 告警: {len(pack.warnings)} 条",
            markup=False,
        )
        for item in pack.findings:
            console.print(f"- [{item.id}/{item.source_id}] {item.claim}", markup=False)
        if pack.gaps:
            console.print("\n剩余缺口:", markup=False)
            for gap in pack.gaps:
                console.print(f"- {gap}", markup=False)
        if output is not None:
            out_path = Path(output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(pack.model_dump_json(indent=2), encoding="utf-8")
            console.print(f"\n已保存证据包到 {out_path}", markup=False)
    except (ValueError, RuntimeError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(2) from None
    except KeyboardInterrupt:
        console.print("\nResearch cancelled.")
    finally:
        flush_langfuse()


@app.command("gateway")
def gateway(
    host: str = typer.Option(
        "127.0.0.1", "--host", help="Local bind address: 127.0.0.1 or localhost"
    ),
    port: int | None = typer.Option(
        None, "--port", help="Defaults to gateway.port in configuration"
    ),
):
    """启动本机 HTTP / SSE 接口与 /docs 调试页面。"""
    import uvicorn

    from chapterflow.api.app import create_app
    from chapterflow.config.loader import load_config
    from chapterflow.session.checkpoint import run_async

    if host not in ("127.0.0.1", "localhost"):
        raise typer.BadParameter("This local gateway supports only 127.0.0.1 or localhost")
    config = load_config()
    listen_port = port if port is not None else config.gateway.port
    if not 1 <= listen_port <= 65535:
        raise typer.BadParameter("Port must be between 1 and 65535")
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(config=config),
            host=host,
            port=listen_port,
            workers=1,
            loop="asyncio",
            timeout_graceful_shutdown=5,
        )
    )
    console.print(
        f"Agent API: http://{host}:{listen_port}  Docs: http://{host}:{listen_port}/docs",
        markup=False,
    )
    try:
        # 与 CLI 一样，在 Windows SelectorEventLoop 内管理本地 checkpoint 生命周期。
        run_async(server.serve())
    except KeyboardInterrupt:
        console.print("Gateway stopped.")
    if not server.started:
        raise typer.Exit(1) from None


@app.command("check")
def check_lesson(
    lesson: int = typer.Argument(..., help="Lesson number: 4, 5, 6, 7, 8 or 9"),
    live: bool = typer.Option(
        False, "--live", help="Lesson 6/7/8/9: also check real local services"
    ),
):
    """Run a lesson's local checks without manually activating Python."""
    import subprocess
    import sys

    scripts = {
        4: "check_lesson4.py",
        5: "check_lesson5_exercises.py",
        6: "check_lesson6.py",
        7: "check_lesson7.py",
        8: "check_lesson8.py",
        9: "check_fastapi.py",
    }
    if lesson not in scripts or (live and lesson not in (6, 7, 8, 9)):
        raise typer.BadParameter("Use check 4, check 5, or check 6/7/8/9 [--live]")
    script = scripts[lesson]
    project = Path(__file__).resolve().parents[2]
    result = subprocess.run([sys.executable, "-B", str(project / "checks" / script)], cwd=project)
    if live and result.returncode == 0:
        live_scripts = {
            7: ("check_runtime_live.py",),
            8: ("check_subagent_live.py",),
            9: ("check_fastapi_live.py",),
        }.get(
            lesson,
            ("check_sandbox_live.py", "check_local_checkpoint.py", "check_sandbox_allowlist.py"),
        )
        for script in live_scripts:
            result = subprocess.run(
                [sys.executable, "-B", str(project / "checks" / script)], cwd=project
            )
            if result.returncode:
                break
    raise typer.Exit(result.returncode)


@app.command("checkpoint-setup")
def checkpoint_setup():
    """Create/migrate checkpoint tables once, without calling a model."""
    import sqlite3

    from chapterflow.config.loader import load_config
    from chapterflow.session.checkpoint import run_async, setup_checkpoints

    try:
        checkpoint_path = load_config().checkpoint_path
        run_async(setup_checkpoints(checkpoint_path))
    except ValueError as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(2) from None
    except (sqlite3.Error, OSError) as exc:
        console.print(
            f"Database setup failed ({type(exc).__name__}). Check the SQLite directory permissions."
        )
        raise typer.Exit(1) from None
    console.print("Checkpoint tables are ready.")


@app.command("checkpoint-state")
def checkpoint_state(session_id: str = typer.Option("cli:default", "--session", "-s")):
    """Inspect saved messages and pending nodes; does not invoke the model."""
    import sqlite3

    from chapterflow.config.loader import load_config
    from chapterflow.session.checkpoint import open_checkpointer, run_async

    config = load_config()
    try:
        checkpoint_path = config.checkpoint_path

        async def inspect():
            async with open_checkpointer(checkpoint_path) as checkpointer:
                agent_loop = _make_agent_loop(config, None, checkpointer)
                try:
                    snapshot = await agent_loop.inspect_state(session_id)
                    console.print(f"Thread: {session_id}", markup=False)
                    console.print(
                        f"Next: {snapshot.next}  Iterations: {snapshot.values.get('iterations', 0)}"
                    )
                    for index, msg in enumerate(snapshot.values.get("messages", []), 1):
                        console.print(f"{index}. {type(msg).__name__}  id={msg.id}", markup=False)
                finally:
                    await agent_loop.close()

        run_async(inspect())
    except ValueError as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(2) from None
    except (sqlite3.Error, OSError) as exc:
        console.print(
            f"Database read failed ({type(exc).__name__}). Check the SQLite file path and checkpoint-setup."
        )
        raise typer.Exit(1) from None


def _manage_sandbox(session_id: str, *, reset: bool):
    from chapterflow.config.loader import load_config
    from chapterflow.session.checkpoint import open_checkpointer, run_async

    config = load_config()

    async def manage():
        async with open_checkpointer(config.checkpoint_path) as checkpointer:
            agent_loop = _make_agent_loop(config, None, checkpointer)
            try:
                if reset:
                    await agent_loop.reset_sandbox(session_id)
                    console.print("Sandbox destroyed/reset; conversation history retained.")
                else:
                    state = await agent_loop.inspect_state(session_id)
                    binding = state.values.get("sandbox")
                    console.print(f"Session: {session_id}", markup=False)
                    if not binding:
                        console.print("No sandbox binding. Pure chat does not allocate a sandbox.")
                        return
                    console.print(
                        f"Sandbox: {binding['id']}  Policy: {binding['policy_version']}",
                        markup=False,
                    )
                    try:
                        info = await agent_loop.sandbox.gateway.info(binding["id"])
                    except Exception as error:
                        raise RuntimeError(
                            f"Cannot read remote sandbox state ({type(error).__name__}); inspect the service or reset explicitly"
                        ) from None
                    console.print(
                        f"State: {info.status.state}  Expires: {info.expires_at}", markup=False
                    )
                    console.print(
                        f"Allowed destinations: {config.sandbox.allowed_hosts or '(none)'}",
                        markup=False,
                    )
            finally:
                await agent_loop.close()

    try:
        run_async(manage())
    except (ValueError, RuntimeError) as error:
        console.print(str(error), markup=False)
        raise typer.Exit(2) from None
    except Exception as error:
        console.print(f"Sandbox management failed ({type(error).__name__})")
        raise typer.Exit(1) from None


@app.command("sandbox-state")
def sandbox_state(session_id: str = typer.Option("cli:default", "--session", "-s")):
    """Inspect this conversation's sandbox without calling a model."""
    _manage_sandbox(session_id, reset=False)


@app.command("sandbox-reset")
def sandbox_reset(session_id: str = typer.Option("cli:default", "--session", "-s")):
    """Destroy sandbox files and stop pending work; retain conversation messages."""
    _manage_sandbox(session_id, reset=True)


# ============================================================================
# Status Commands
# ============================================================================


@app.command()
def status():
    """Show chapterflow status."""
    from chapterflow.config.loader import get_config_path, load_config

    config_path = get_config_path()
    config = load_config()
    workspace = config.workspace_path

    def mark(ok: bool) -> str:
        return "[green]✓[/green]" if ok else "[red]✗[/red]"

    console.print(f"{__logo__} chapterflow Status\n")
    console.print(f"Config: {config_path} {mark(config_path.exists())}")
    console.print(f"Workspace: {workspace} {mark(workspace.exists())}")

    if config_path.exists():
        console.print(f"Model: {config.agents.defaults.model}")

        providers = config.providers
        for label, p in [
            ("OpenRouter", providers.openrouter),
            ("DeepSeek", providers.deepseek),
        ]:
            console.print(
                f"{label} API: {'[green]✓[/green]' if p.api_key else '[dim]not set[/dim]'}"
            )

        langfuse_status = (
            f"[green]✓ {config.langfuse.host}[/green]"
            if config.langfuse.enabled
            else "[dim]disabled[/dim]"
        )
        console.print(f"Langfuse: {langfuse_status}")


# ============================================================================
# Prompt Management
# ============================================================================


@app.command("inspect-context")
def inspect_context(
    port: int = typer.Option(
        8787, "--port", min=0, max=65535, help="Local preview port; 0 picks a free port"
    ),
    open_browser: bool = typer.Option(
        True, "--open/--no-open", help="Open the preview in your browser"
    ),
    local_prompts: bool = typer.Option(
        False, "--local-prompts", help="Preview local templates without Langfuse"
    ),
):
    """Inspect the assembled system prompt in a colored local browser page."""
    import webbrowser

    from chapterflow.agent.context import ContextBuilder
    from chapterflow.cli.context_preview import create_server
    from chapterflow.config.loader import load_config
    from chapterflow.tracing import init_langfuse

    config = load_config()
    if not local_prompts:
        init_langfuse(config.langfuse)
    try:
        server = create_server(ContextBuilder(config.workspace_path, identity_prompt=config.agents.defaults.identity_prompt), port=port)
    except (OSError, ValueError) as exc:
        console.print(f"[red]Could not start context preview: {exc}[/red]")
        raise typer.Exit(1) from None
    url = f"http://127.0.0.1:{server.server_port}"
    console.print(
        f"Context preview: [link={url}]{url}[/link]\nRefresh the page to reload context. Ctrl+C to stop."
    )
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


@app.command("push-prompts")
def push_prompts_cmd(
    label: str = typer.Option("production", "--label", "-l", help="Label to put on new versions"),
):
    """Upload local prompt templates to Langfuse Prompt Management."""
    from chapterflow.config.loader import load_config
    from chapterflow.prompts import push_prompts
    from chapterflow.tracing import flush_langfuse, init_langfuse

    config = load_config()
    init_langfuse(config.langfuse)
    try:
        pushed = push_prompts(label=label)
    except RuntimeError as e:
        console.print(f"[red]Error: {e}[/red]")
        raise typer.Exit(1) from None
    flush_langfuse()

    if pushed:
        console.print(f"[green]✓[/green] Pushed with label '{label}': {', '.join(pushed)}")
    else:
        console.print("Nothing to push: Langfuse already matches the local templates")


if __name__ == "__main__":
    app()
