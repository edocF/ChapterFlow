"""Prompt templates, optionally managed by Langfuse Prompt Management (not in nanobot).

The .md files in this package are the defaults and stay the source of truth in git
(like Codex's prompts/templates/). When Langfuse is enabled, load_prompt() fetches
the version carrying the configured label (langfuse.promptLabel, default
"production") and falls back to the local file if the prompt does not exist or
Langfuse is unreachable.

Templates use Langfuse's {{variable}} syntax, so local and remote versions compile
the same way. Unknown {{...}} are left untouched.

Workflow:
    chapterflow push-prompts          # upload local templates as new versions
    edit / A-B test in the Langfuse UI, move the "production" label to the winner
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langfuse.model import TemplateParser

from chapterflow.tracing import get_langfuse_client, get_prompt_label

TEMPLATES_DIR = Path(__file__).parent
PROMPT_PREFIX = "chapterflow/"
CACHE_TTL_SECONDS = 300

# Langfuse links each generation to at most one prompt; this is the one we link.
# The versions of all loaded prompts are still recorded in metadata["prompt_versions"].
LINKED_PROMPT = "memory-instructions"


@dataclass
class Prompt:
    name: str
    template: str
    version: int | None = None  # None means the local .md file was used
    client: Any = None  # Langfuse prompt client, needed to link generations

    def compile(self, **variables: Any) -> str:
        return TemplateParser.compile_template(self.template, variables)


DEFAULT_LABEL = "production"

_loaded: dict[str, Prompt] = {}
# (name, label) pairs Langfuse does not have; remembered for the process lifetime
# so each turn does not re-request and re-log a 404.
_missing: set[tuple[str, str]] = set()


def read_local_prompt(name: str) -> str:
    return (TEMPLATES_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def _fetch(client: Any, name: str, label: str, fallback: str) -> Any | None:
    if (name, label) in _missing:
        return None
    remote = client.get_prompt(
        PROMPT_PREFIX + name,
        label=label,
        fallback=fallback,
        cache_ttl_seconds=CACHE_TTL_SECONDS,
    )
    if remote.is_fallback:
        _missing.add((name, label))
        return None
    return remote


def load_prompt(name: str, *, required_variables: tuple[str, ...] = ()) -> Prompt:
    """
    Load a prompt from Langfuse or the local template.

    Tries the configured label, then DEFAULT_LABEL, so an experiment label
    (e.g. "candidate") only needs to exist on the prompt under test.
    """
    local = read_local_prompt(name)
    prompt = Prompt(name=name, template=local)

    client = get_langfuse_client()
    if client is not None:
        label = get_prompt_label()
        remote = _fetch(client, name, label, local)
        if remote is None and label != DEFAULT_LABEL:
            remote = _fetch(client, name, DEFAULT_LABEL, local)
        if remote is not None and all(
            "{{" + key + "}}" in remote.prompt for key in required_variables
        ):
            prompt = Prompt(
                name=name, template=remote.prompt, version=remote.version, client=remote
            )

    _loaded[name] = prompt
    return prompt


def prompt_metadata() -> dict[str, Any]:
    """
    Run metadata describing the prompts used to build the latest system prompt.

    Merge it into RunnableConfig["metadata"]. "langfuse_prompt" only links
    generations that run inside a chain (e.g. a LangGraph node).
    """
    metadata: dict[str, Any] = {
        "prompt_versions": {name: p.version or "local" for name, p in _loaded.items()}
    }
    linked = _loaded.get(LINKED_PROMPT)
    if linked and linked.client is not None:
        metadata["langfuse_prompt"] = linked.client
    return metadata


def push_prompts(label: str = DEFAULT_LABEL) -> list[str]:
    """
    Upload local templates whose text differs from the labelled Langfuse version.

    Each upload creates a new version and moves `label` onto it.
    Returns the names that were pushed.
    """
    client = get_langfuse_client()
    if client is None:
        raise RuntimeError("Langfuse is not enabled")

    pushed = []
    for path in sorted(TEMPLATES_DIR.glob("*.md")):
        name = path.stem
        local = read_local_prompt(name)
        try:
            current = client.get_prompt(
                PROMPT_PREFIX + name, label=label, cache_ttl_seconds=0
            ).prompt
        except Exception:
            current = None
        if current == local:
            continue
        client.create_prompt(
            name=PROMPT_PREFIX + name,
            prompt=local,
            labels=[label],
            type="text",
            commit_message="push-prompts from local templates",
        )
        pushed.append(name)
    return pushed
