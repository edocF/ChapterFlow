"""Stage 3B: InteractiveSpecialist node with Playwright render self-repair loop."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ValidationError

from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    AuthoringState,
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
)
from chapterflow.authoring.render_worker import RenderResult
from chapterflow.authoring.stage_agent import (
    InspectLocalRenderTool,
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.runtime.events import ProgressCallback

_MAX_REPAIR_ROUNDS = 2

_SKILLS_ROOT = Path(__file__).resolve().parents[2] / "skills"

_INTERACTIVE_SYSTEM_PROMPT = (
    "You are the InteractiveSpecialist for an interactive technical textbook.\n"
    "Build one verified interactive component matching the provided InteractiveSpec.\n"
    "Rules:\n"
    '1. If kind == "scenario": emit declarative JSON in "scenario_dsl" containing\n'
    '   "steps" (with "id", "prompt", "options" -> [{"id", "label", "next_state",\n'
    '   "feedback"}]) and "summary", with "html": null, "animation_spec": null, and\n'
    '   "telemetry_schema" matching spec.telemetry_fields (rendered by the trusted host React component).\n'
    '2. If kind == "animation": emit a Remotion Player declarative "animation_spec" JSON\n'
    "   following the installed Remotion Best Practices & Remotion Video Director skills:\n"
    "   - Frame-driven timing ONLY (durations in frames at fps=30, e.g. 90 frames = 3s;\n"
    "     never rely on CSS transitions or async timers).\n"
    "   - Choose a visual style from remotion-video-director:\n"
    '     "minimal" (one idea per frame, high contrast), "data" (navy, metrics & flow),\n'
    '     "narrative" (warm editorial), or "terminal" (code/engineering).\n'
    '   - Provide 2 to 6 paced "scenes", each with "id", "title", "duration_frames" (30..300),\n'
    '     "caption", "transition" ("cut" | "fade" | "slide"), and "elements" (each with\n'
    '     "id", "kind": "heading"|"text"|"badge"|"code"|"box"|"arrow"|"metric"|"list",\n'
    '     "content", optional "subtext", optional "x"/"y" 0..100, "enter_frame" >= 0,\n'
    '     "motion": "fade"|"slide_up"|"scale_spring"|"typewriter"|"highlight",\n'
    '     "tone": "default"|"accent"|"success"|"warning"|"danger"|"muted").\n'
    '   - Set "html": null, "scenario_dsl": null, and "telemetry_schema" matching spec.telemetry_fields.\n'
    '3. If kind == "simulator": emit self-contained "html" (HTML/CSS/JS) using CSS theme\n'
    "   variables (--cf-bg, --cf-fg, --cf-accent), responsive layout, and controls\n"
    '   that visibly change the example, with "scenario_dsl": null,\n'
    '   "animation_spec": null, and no external network dependencies.\n'
    "4. If image_search or inspect_image tools are provided and visuals help the component,\n"
    "   use them and record shortlisted URLs in image_urls.\n"
    "5. Do NOT call inspect_render_image during initial generation (no screenshots exist yet).\n"
    "   ONLY call inspect_render_image during render self-repair when explicit screenshot file\n"
    "   paths (light_png / dark_png) are provided in the repair prompt.\n"
    "6. Output ONLY a valid InteractiveArtifact JSON object:\n"
    "   {\n"
    '     "component_id": "string",\n'
    '     "kind": "simulator" | "scenario" | "animation",\n'
    '     "html": "string | null",\n'
    '     "scenario_dsl": {"steps": [...]} | null,\n'
    '     "animation_spec": {"fps": 30, "width": 960, "height": 540, "style": "minimal", "scenes": [...]} | null,\n'
    '     "telemetry_schema": {"fields": ["string"]},\n'
    '     "verification_passed": false,\n'
    '     "issues": [],\n'
    '     "image_urls": []\n'
    "   }"
)


@lru_cache(maxsize=1)
def _load_remotion_skill_context() -> str:
    """Load concise static Remotion skill guidance from installed chapterflow/skills."""
    sections: list[str] = []
    skill_files = (
        (
            "remotion-best-practices",
            _SKILLS_ROOT / "remotion-best-practices" / "remotion-markup" / "timing.md",
        ),
        (
            "remotion-video-director",
            _SKILLS_ROOT / "remotion-video-director" / "references" / "remotion-patterns.md",
        ),
    )
    for label, path in skill_files:
        if path.is_file():
            excerpt = path.read_text(encoding="utf-8").strip()[:1200]
            if excerpt:
                sections.append(f"[{label} ({path.name})]\n{excerpt}")
    if not sections:
        return ""
    return (
        "\n\nInstalled Remotion Skills Reference (apply to kind='animation' and motion pacing):\n"
        + "\n\n".join(sections)
    )


def _interactive_system_prompt() -> str:
    return _INTERACTIVE_SYSTEM_PROMPT + _load_remotion_skill_context()


def _subthread_id(base: str, suffix: str) -> str:
    candidate = f"{base}:{suffix}"
    if len(candidate) <= 255:
        return candidate
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]
    max_suffix = 255 - len(digest) - 1
    return f"{digest}:{suffix[:max_suffix]}"


def _strip_markdown_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _coerce_model[T: BaseModel](raw: Any, cls: type[T]) -> T | None:
    if raw is None:
        return None
    if isinstance(raw, cls):
        return raw
    if isinstance(raw, dict):
        return cls.model_validate(raw)
    return None


def _state_interactive_artifact(
    state_artifacts: Any, component_id: str
) -> InteractiveArtifact | None:
    if not isinstance(state_artifacts, dict):
        return None
    return _coerce_model(state_artifacts.get(component_id), InteractiveArtifact)


def _resolve_repair_targets(
    pending_repair: Any,
    chapter_script: ChapterScript,
) -> tuple[set[str], str]:
    """Return (component_ids_to_repair, feedback) when targeting interactive."""
    if not isinstance(pending_repair, dict) or not pending_repair:
        return set(), ""
    target_stage = pending_repair.get("target_stage") or pending_repair.get("stage")
    if target_stage != "interactive" and not pending_repair.get("repair_interactive"):
        return set(), ""

    known_ids = {item.component_id for item in chapter_script.interactions}
    repair_ids: set[str] = set()

    raw_ids = pending_repair.get("component_ids")
    if isinstance(raw_ids, (list, tuple, set)):
        for item in raw_ids:
            if isinstance(item, str) and item in known_ids:
                repair_ids.add(item)

    target_id = pending_repair.get("target_id")
    if isinstance(target_id, str) and target_id in known_ids:
        repair_ids.add(target_id)

    if not repair_ids:
        repair_ids = set(known_ids)

    feedback = str(pending_repair.get("feedback") or "")
    return repair_ids, feedback


def _parse_interactive_artifact(raw_text: str, *, spec: InteractiveSpec) -> InteractiveArtifact:
    cleaned = _strip_markdown_fences(raw_text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("InteractiveArtifact output must be a JSON object")

    normalized = dict(data)
    if not normalized.get("component_id"):
        normalized["component_id"] = spec.component_id
    elif normalized["component_id"] != spec.component_id:
        raise ValueError(
            f"InteractiveArtifact component_id {normalized['component_id']!r} "
            f"does not match expected {spec.component_id!r}"
        )
    if not normalized.get("kind"):
        normalized["kind"] = spec.kind
    elif normalized["kind"] != spec.kind:
        raise ValueError(
            f"InteractiveArtifact kind {normalized['kind']!r} "
            f"does not match expected {spec.kind!r}"
        )
    normalized.setdefault("html", None)
    normalized.setdefault("scenario_dsl", None)
    normalized.setdefault("animation_spec", None)
    normalized.setdefault("telemetry_schema", {"fields": list(spec.telemetry_fields)})
    normalized.setdefault("verification_passed", False)
    normalized.setdefault("issues", [])
    normalized.setdefault("image_urls", [])

    artifact = InteractiveArtifact.model_validate(normalized)
    if artifact.kind == "simulator" and not (artifact.html and artifact.html.strip()):
        raise ValueError("Simulator InteractiveArtifact requires non-empty 'html'")
    if artifact.kind == "scenario" and not isinstance(artifact.scenario_dsl, dict):
        raise ValueError("Scenario InteractiveArtifact requires a 'scenario_dsl' JSON object")
    if artifact.kind == "animation":
        scenes = (
            artifact.animation_spec.get("scenes")
            if isinstance(artifact.animation_spec, dict)
            else None
        )
        if not isinstance(scenes, list) or not scenes:
            raise ValueError(
                "Animation InteractiveArtifact requires 'animation_spec' with non-empty 'scenes'"
            )
    return artifact


async def _parse_with_schema_retry(
    *,
    agent: Any,
    raw_text: str,
    spec: InteractiveSpec,
    actor: str,
    thread_id: str,
    on_progress: ProgressCallback | None,
    max_iterations: int,
) -> InteractiveArtifact:
    try:
        return _parse_interactive_artifact(raw_text, spec=spec)
    except (ValidationError, ValueError) as exc:
        retry_prompt = (
            f"Your previous response failed InteractiveArtifact validation:\n{exc}\n\n"
            "Return ONLY a valid InteractiveArtifact JSON object fixing these errors."
        )
        retry_result = await run_stage_agent(
            agent,
            retry_prompt,
            stage="interactive",
            actor=actor,
            thread_id=thread_id,
            frozen_env="",
            on_progress=on_progress,
            max_iterations=max_iterations,
        )
        return _parse_interactive_artifact(
            str(retry_result.get("output_text") or ""),
            spec=spec,
        )


def _evaluate_render_result(artifact: InteractiveArtifact, res: RenderResult) -> list[str]:
    issues: list[str] = []
    for err in res.console_errors:
        issues.append(f"console_error: {err}")
    for err in res.page_errors:
        issues.append(f"page_error: {err}")
    if artifact.kind == "scenario":
        steps = artifact.scenario_dsl.get("steps") if isinstance(artifact.scenario_dsl, dict) else None
        if not isinstance(steps, list) or not steps:
            issues.append("Scenario DSL missing non-empty 'steps'")
    elif artifact.kind == "animation":
        scenes = (
            artifact.animation_spec.get("scenes")
            if isinstance(artifact.animation_spec, dict)
            else None
        )
        if not isinstance(scenes, list) or not scenes:
            issues.append("Animation spec missing non-empty 'scenes'")
    elif not (artifact.html and artifact.html.strip()):
        issues.append("Simulator missing non-empty 'html'")
    return issues


def _build_interactive_prompt(
    *,
    chapter_script: ChapterScript,
    spec: InteractiveSpec,
    repair_feedback: str = "",
    existing_artifact: InteractiveArtifact | None = None,
) -> str:
    payload: dict[str, Any] = {
        "chapter_key": chapter_script.chapter_key,
        "chapter_title": chapter_script.title,
        "running_example": chapter_script.running_example,
        "glossary": dict(chapter_script.glossary),
        "interaction_spec": spec.model_dump(mode="json"),
    }
    instructions = [
        f"Build InteractiveArtifact for component {spec.component_id!r} (kind={spec.kind!r}).",
    ]
    if repair_feedback or existing_artifact is not None:
        payload["repair_feedback"] = repair_feedback
        if existing_artifact is not None:
            payload["existing_artifact"] = existing_artifact.model_dump(mode="json")
        instructions.append(
            "Revise the existing InteractiveArtifact to resolve repair_feedback while "
            "preserving its component_id, kind, and expected_insight."
        )
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"{' '.join(instructions)}\nContext:\n{body}"


def _build_self_repair_prompt(
    *,
    spec: InteractiveSpec,
    issues: list[str],
    render_res: RenderResult,
    repair_round: int,
) -> str:
    diagnostics = {
        "component_id": spec.component_id,
        "kind": spec.kind,
        "repair_round": repair_round,
        "max_repair_rounds": _MAX_REPAIR_ROUNDS,
        "console_errors": list(render_res.console_errors),
        "page_errors": list(render_res.page_errors),
        "interaction_events_count": len(render_res.interaction_events),
        "screenshots": {
            "light_png": str(render_res.light_png),
            "dark_png": str(render_res.dark_png),
        },
        "issues": list(issues),
    }
    hint = "Fix the reported issues and ensure controls visibly update the example."
    body = json.dumps(diagnostics, ensure_ascii=False, indent=2)
    return (
        f"Render verification failed on attempt {repair_round} of {_MAX_REPAIR_ROUNDS}.\n"
        f"{hint}\n"
        f"Diagnostics:\n{body}\n\n"
        "Return ONLY a corrected InteractiveArtifact JSON object."
    )


def make_interactive_node(
    chat_model: BaseChatModel | None,
    render_worker: Any,
    artifact_root: Path,
    *,
    image_search_tool: BaseTool | None = None,
    inspect_tool: InspectImageTool | None = None,
) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]:
    """Build the Stage 3B LangGraph node for interactive authoring and render verification."""

    async def interactive_node(
        state: AuthoringState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        book_id = state.get("book_id")
        chapter_key = state.get("chapter_key")
        if not book_id or not chapter_key:
            raise ValueError("AuthoringState requires non-empty 'book_id' and 'chapter_key'")

        store = ArtifactStore(artifact_root, book_id, chapter_key)
        chapter_script = _coerce_model(
            state.get("chapter_script"), ChapterScript
        ) or store.load_json("chapter_script.json", ChapterScript)
        if chapter_script is None:
            raise ValueError("AuthoringState requires 'chapter_script'")

        frozen_env = state.get("frozen_env", "")
        pending_repair = state.get("pending_repair")
        revision_round = int(state.get("revision_round", 0))
        state_artifacts = state.get("interactive_artifacts")

        configurable = (config or {}).get("configurable", {})
        on_progress: ProgressCallback | None = (
            configurable.get("on_progress") if isinstance(configurable, dict) else None
        )
        raw_thread_id = (
            configurable.get("thread_id") if isinstance(configurable, dict) else None
        )
        base_thread_id = str(raw_thread_id or f"{book_id}:{chapter_key}")

        repair_component_ids, repair_feedback = _resolve_repair_targets(
            pending_repair, chapter_script
        )

        local_render_tool = InspectLocalRenderTool(renders_root=store.base_dir / "renders")
        tools: list[BaseTool] = [
            *(tool for tool in (image_search_tool, inspect_tool) if tool is not None),
            local_render_tool,
        ]
        interactive_artifacts: dict[str, InteractiveArtifact] = {}

        for spec in chapter_script.interactions:
            artifact_name = f"interactive/{spec.component_id}.json"
            persisted = store.load_json(artifact_name, InteractiveArtifact)
            needs_repair = spec.component_id in repair_component_ids

            if persisted is not None and not needs_repair:
                interactive_artifacts[spec.component_id] = persisted
                continue

            existing_artifact = (
                persisted
                if persisted is not None
                else _state_interactive_artifact(state_artifacts, spec.component_id)
            )
            actor = f"InteractiveSpecialist:{spec.component_id}"
            agent_spec = StageAgentSpec(
                stage="interactive",
                actor=actor,
                system_prompt=_interactive_system_prompt(),
                tools=tools,
                max_iterations=6,
                use_inspect_image=(inspect_tool is not None),
                use_local_render_image=True,
            )
            agent = build_stage_agent(
                agent_spec,
                chat_model=chat_model,
                inspect_tool=inspect_tool,
                local_render_tool=local_render_tool,
                checkpointer=InMemorySaver(),
            )
            thread_id = _subthread_id(
                base_thread_id, f"interactive:{spec.component_id}:{revision_round}"
            )
            prompt = _build_interactive_prompt(
                chapter_script=chapter_script,
                spec=spec,
                repair_feedback=repair_feedback if needs_repair else "",
                existing_artifact=existing_artifact if needs_repair else None,
            )

            initial_result = await run_stage_agent(
                agent,
                prompt,
                stage="interactive",
                actor=actor,
                thread_id=thread_id,
                frozen_env=frozen_env,
                on_progress=on_progress,
                max_iterations=agent_spec.max_iterations,
            )
            artifact = await _parse_with_schema_retry(
                agent=agent,
                raw_text=str(initial_result.get("output_text") or ""),
                spec=spec,
                actor=actor,
                thread_id=thread_id,
                on_progress=on_progress,
                max_iterations=agent_spec.max_iterations,
            )

            passed = False
            issues: list[str] = []
            for repair_round in range(_MAX_REPAIR_ROUNDS + 1):
                render_dir = store.base_dir / "renders" / spec.component_id / f"round_{repair_round}"
                render_res = await render_worker.render_interactive(artifact, render_dir)
                issues = _evaluate_render_result(artifact, render_res)
                if not issues:
                    passed = True
                    break
                if repair_round >= _MAX_REPAIR_ROUNDS:
                    passed = False
                    break

                repair_prompt = _build_self_repair_prompt(
                    spec=spec,
                    issues=issues,
                    render_res=render_res,
                    repair_round=repair_round + 1,
                )
                repair_result = await run_stage_agent(
                    agent,
                    repair_prompt,
                    stage="interactive",
                    actor=actor,
                    thread_id=thread_id,
                    frozen_env="",
                    on_progress=on_progress,
                    max_iterations=agent_spec.max_iterations,
                )
                artifact = await _parse_with_schema_retry(
                    agent=agent,
                    raw_text=str(repair_result.get("output_text") or ""),
                    spec=spec,
                    actor=actor,
                    thread_id=thread_id,
                    on_progress=on_progress,
                    max_iterations=agent_spec.max_iterations,
                )

            final_artifact = artifact.model_copy(
                update={
                    "verification_passed": passed,
                    "issues": [] if passed else issues,
                }
            )
            store.save_json(artifact_name, final_artifact)
            interactive_artifacts[spec.component_id] = final_artifact

        return {
            "interactive_artifacts": interactive_artifacts,
            "pending_repair": None,
        }

    return interactive_node
