"""Stage 2: Pedagogical Architect node producing validated ChapterScript."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ValidationError

from chapterflow.authoring.artifacts import (
    ArtifactStore,
)
from chapterflow.authoring.models import (
    AuthoringState,
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    ResearchBrief,
)
from chapterflow.authoring.stage_agent import (
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.runtime.events import ProgressCallback

_ARCHITECT_SYSTEM_PROMPT = (
    "You are the Pedagogical Architect. Plan a clear, intuition-first technical tutorial for human readers—primarily prose, mental models, visual diagrams/animations, and concise pseudocode (not a bloated code lab). Use the stated audience and project context.\n"
    "Do NOT write chapter prose. Output ONLY a valid ChapterScript JSON object.\n"
    "Design rules:\n"
    "1. Break the chapter into 3 to 5 progressive sections (SectionSpec), each with:\n"
    "   - section_id, title, entry_state (learner's starting mental state),\n"
    "     conflict (cognitive tension or question), target_leap (one concise reader-facing takeaway sentence—never internal author rubrics),\n"
    "     hook (transition to next section), and key_takeaway_anchors (keep the whole chapter to 3-5 memorable takeaways).\n"
    "2. Define ONE relatable, self-evident running_example (grounded in everyday intuition rather than arbitrary business rules) and ONE glossary used across the chapter.\n"
    "3. Plan zero to two restrained, inline visual components that clarify mechanisms without stealing focus from the prose (InteractiveSpec):\n"
    '   - kind="diagram" for hand-drawn Excalidraw static diagrams (architecture, loop, data flow, before/after comparison);\n'
    '   - kind="animation" for compact inline HTML+SVG step-by-step visual explainer animations (state transitions, loops, growing context, with simple Play/Pause/Prev/Next controls only—never full-page posters or complex interactive forms/quizzes).\n'
    "   Every component's section_id must match one of the chapter's sections.\n"
    "   Specify placement ('before_explain' or 'after_explain'), title, prompt_goal,\n"
    "   initial_state, controls and expected_insight. Use an empty telemetry_fields list.\n"
    "Output ONLY valid JSON matching the ChapterScript schema:\n"
    "{\n"
    '  "chapter_key": "string",\n'
    '  "title": "string",\n'
    '  "running_example": "string",\n'
    '  "glossary": {"term": "definition"},\n'
    '  "sections": [\n'
    "    {\n"
    '      "section_id": "string",\n'
    '      "title": "string",\n'
    '      "entry_state": "string",\n'
    '      "conflict": "string",\n'
    '      "target_leap": "string",\n'
    '      "hook": "string",\n'
    '      "key_takeaway_anchors": ["string"]\n'
    "    }\n"
    "  ],\n"
    '  "interactions": [\n'
    "    {\n"
    '      "component_id": "string",\n'
    '      "section_id": "string",\n'
    '      "kind": "diagram" | "animation",\n'
    '      "placement": "before_explain" | "after_explain",\n'
    '      "title": "string",\n'
    '      "prompt_goal": "string",\n'
    '      "initial_state": {},\n'
    '      "controls": ["string"],\n'
    '      "expected_insight": "string",\n'
    '      "telemetry_fields": ["string"]\n'
    "    }\n"
    "  ]\n"
    "}"
)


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


def _find_chapter(blueprint: BookBlueprint | None, chapter_key: str) -> BlueprintChapter | None:
    if blueprint is None:
        return None
    for chapter in blueprint.chapters:
        if chapter.chapter_key == chapter_key:
            return chapter
    return None


def _is_architect_repair(pending_repair: Any) -> bool:
    if not isinstance(pending_repair, dict) or not pending_repair:
        return False
    target_stage = pending_repair.get("target_stage") or pending_repair.get("stage")
    return target_stage == "architect"


def _build_architect_prompt(
    *,
    book_id: str,
    chapter_key: str,
    blueprint: BookBlueprint | None,
    chapter: BlueprintChapter | None,
    research_brief: ResearchBrief | None,
    feedback_summary: str | None,
    pending_repair: dict[str, Any] | None = None,
    existing_script: ChapterScript | None = None,
) -> str:
    payload: dict[str, Any] = {
        "book_id": book_id,
        "chapter_key": chapter_key,
    }
    if blueprint is not None:
        payload["book_title"] = blueprint.title
        payload["book_goal"] = blueprint.goal
    if chapter is not None:
        payload["chapter"] = {
            "title": chapter.title,
            "intent": chapter.intent,
            "focus": chapter.focus,
            "prerequisites": list(chapter.prerequisites),
        }
    if feedback_summary:
        payload["editorial_request"] = feedback_summary
    if research_brief is not None:
        payload["research_brief"] = research_brief.model_dump(mode="json")

    if pending_repair is not None:
        payload["repair_feedback"] = str(pending_repair.get("feedback") or "")
        if pending_repair.get("target_id"):
            payload["target_id"] = pending_repair["target_id"]
        if existing_script is not None:
            payload["existing_script"] = existing_script.model_dump(mode="json")
        body = json.dumps(payload, ensure_ascii=False, indent=2)
        return (
            "Patch the existing ChapterScript JSON to address the repair feedback while "
            "preserving unaffected section_ids and component_ids where reasonable.\n"
            f"Context:\n{body}"
        )

    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"Design the ChapterScript JSON for this chapter.\nContext:\n{body}"


def make_architect_node(
    chat_model: BaseChatModel | None,
    artifact_root: Path,
) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]:
    """Build the Stage 2 LangGraph node producing a validated ChapterScript."""

    async def architect_node(
        state: AuthoringState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        book_id = state.get("book_id")
        chapter_key = state.get("chapter_key")
        if not book_id or not chapter_key:
            raise ValueError("AuthoringState requires non-empty 'book_id' and 'chapter_key'")

        frozen_env = state.get("frozen_env", "")
        feedback_summary = state.get("editorial_request")
        blueprint = _coerce_model(state.get("blueprint"), BookBlueprint)
        chapter = _find_chapter(blueprint, chapter_key)
        research_brief = _coerce_model(state.get("research_brief"), ResearchBrief)
        pending_repair = state.get("pending_repair")
        revision_round = int(state.get("revision_round", 0))

        configurable = (config or {}).get("configurable", {})
        on_progress: ProgressCallback | None = (
            configurable.get("on_progress") if isinstance(configurable, dict) else None
        )
        raw_thread_id = (
            configurable.get("thread_id") if isinstance(configurable, dict) else None
        )
        base_thread_id = str(raw_thread_id or f"{book_id}:{chapter_key}")

        store = ArtifactStore(artifact_root, book_id, chapter_key)
        existing_script = store.load_json("chapter_script.json", ChapterScript)
        is_repair = _is_architect_repair(pending_repair)

        if existing_script is not None and not is_repair:
            return {
                "chapter_script": existing_script,
                "current_stage": "produce",
                "pending_repair": None,
            }

        prior_script = existing_script or _coerce_model(
            state.get("chapter_script"), ChapterScript
        )
        prompt = _build_architect_prompt(
            book_id=book_id,
            chapter_key=chapter_key,
            blueprint=blueprint,
            chapter=chapter,
            research_brief=research_brief,
            feedback_summary=feedback_summary,
            pending_repair=pending_repair if is_repair else None,
            existing_script=prior_script if is_repair else None,
        )

        spec = StageAgentSpec(
            stage="architect",
            actor="PedagogicalArchitect",
            system_prompt=_ARCHITECT_SYSTEM_PROMPT,
            tools=[],
            max_iterations=3,
        )
        agent = build_stage_agent(
            spec,
            chat_model=chat_model,
            checkpointer=InMemorySaver(),
        )
        suffix = f"architect:repair:{revision_round}" if is_repair else f"architect:{revision_round}"
        thread_id = _subthread_id(base_thread_id, suffix)

        result = await run_stage_agent(
            agent,
            prompt,
            stage="architect",
            actor=spec.actor,
            thread_id=thread_id,
            frozen_env=frozen_env,
            on_progress=on_progress,
            max_iterations=spec.max_iterations,
        )
        raw_text = _strip_markdown_fences(str(result.get("output_text") or ""))
        try:
            script = ChapterScript.model_validate_json(raw_text)
        except (ValidationError, ValueError) as exc:
            retry_prompt = (
                f"Your previous response failed ChapterScript validation:\n{exc}\n\n"
                "Return ONLY a valid ChapterScript JSON object fixing these errors, "
                "with no chapter prose."
            )
            retry_result = await run_stage_agent(
                agent,
                retry_prompt,
                stage="architect",
                actor=spec.actor,
                thread_id=thread_id,
                frozen_env="",
                on_progress=on_progress,
                max_iterations=spec.max_iterations,
            )
            retry_text = _strip_markdown_fences(str(retry_result.get("output_text") or ""))
            script = ChapterScript.model_validate_json(retry_text)

        if not script.chapter_key:
            script = script.model_copy(update={"chapter_key": chapter_key})

        store.save_json("chapter_script.json", script)
        return {
            "chapter_script": script,
            "current_stage": "produce",
            "pending_repair": None,
        }

    return architect_node
