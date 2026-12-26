"""Stage 3A: Serial section-by-section LeadAuthor node for technical tutorials."""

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

from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    AuthoringState,
    ChapterScript,
    InteractiveSpec,
    ResearchBrief,
    SectionDraft,
    SectionSpec,
)
from chapterflow.authoring.stage_agent import (
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.runtime.events import ProgressCallback

_LEAD_AUTHOR_SYSTEM_PROMPT = (
    "You are the LeadAuthor for a modern Chinese technical book.\n"
    "Write clear, engaging, intuition-first tutorials for beginners unless the brief specifies another language. "
    "Use your own editorial judgment to organize each section naturally—do not follow a rigid mechanical template.\n"
    "Core editorial stance:\n"
    "- Prioritize clear prose, mental models, concrete traces, and visual anchors (diagrams/animations) over long code listings.\n"
    "- When code helps clarify a mechanism, use concise pseudocode (roughly 8-20 lines) to show the core idea rather than full runnable engineering boilerplate.\n"
    "- Anchor explanations in the chapter's running_example and glossary, and build smoothly on prior_summaries from preceding sections.\n"
    "- Never write HTML, CSS, or JavaScript for visual/interactive components. Place each assigned placeholder "
    "{{interaction:<component_id>}} at the specified placement (before_explain or after_explain) with natural lead-in and follow-up prose.\n"
    "- Never leak internal authoring briefs or acceptance checklists into reader-facing prose.\n"
    "Output ONLY a valid SectionDraft JSON object:\n"
    "{\n"
    '  "section_id": "string",\n'
    '  "title": "string",\n'
    '  "markdown": "string",\n'
    '  "summary_for_next": "string",\n'
    '  "interaction_anchors": ["component_id"]\n'
    "}\n"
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


def _resolve_repair_targets(
    pending_repair: Any,
    chapter_script: ChapterScript,
) -> tuple[set[str], bool, str]:
    """Return (section_ids_to_repair, repair_assessment, feedback) when targeting author."""
    if not isinstance(pending_repair, dict) or not pending_repair:
        return set(), False, ""
    target_stage = pending_repair.get("target_stage") or pending_repair.get("stage")
    if target_stage != "author":
        return set(), False, ""

    known_section_ids = {section.section_id for section in chapter_script.sections}
    repair_section_ids: set[str] = set()

    raw_section_ids = pending_repair.get("section_ids")
    if isinstance(raw_section_ids, (list, tuple, set)):
        for item in raw_section_ids:
            if isinstance(item, str) and item in known_section_ids:
                repair_section_ids.add(item)

    target_id = pending_repair.get("target_id")
    if isinstance(target_id, str) and target_id in known_section_ids:
        repair_section_ids.add(target_id)

    repair_assessment = bool(pending_repair.get("assessment") or target_id == "assessment")

    if not repair_section_ids and not repair_assessment:
        repair_section_ids = set(known_section_ids)
        repair_assessment = True

    feedback = str(pending_repair.get("feedback") or "")
    return repair_section_ids, repair_assessment, feedback


def _parse_section_draft(raw_text: str, *, section: SectionSpec) -> SectionDraft:
    cleaned = _strip_markdown_fences(raw_text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("SectionDraft output must be a JSON object")
    normalized = dict(data)
    if not normalized.get("section_id"):
        normalized["section_id"] = section.section_id
    if not normalized.get("title"):
        normalized["title"] = section.title
    return SectionDraft.model_validate(normalized)


def _build_section_prompt(
    *,
    chapter_script: ChapterScript,
    section: SectionSpec,
    prior_summaries: list[dict[str, str]],
    research_brief: ResearchBrief | None,
    assigned_interactions: list[InteractiveSpec],
    editorial_request: str | None = None,
    repair_feedback: str = "",
    existing_markdown: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "chapter_key": chapter_script.chapter_key,
        "chapter_title": chapter_script.title,
        "running_example": chapter_script.running_example,
        "glossary": dict(chapter_script.glossary),
        "section": section.model_dump(mode="json"),
        "prior_summaries": list(prior_summaries),
    }
    if editorial_request:
        payload["editorial_request"] = editorial_request
    if research_brief is not None:
        payload["research_brief"] = {
            "findings": [item.model_dump(mode="json") for item in research_brief.findings],
            "analogies": list(research_brief.analogies),
            "case_studies": list(research_brief.case_studies),
            "misconceptions": list(research_brief.misconceptions),
            "evidence_gaps": list(research_brief.evidence_gaps),
        }
    if assigned_interactions:
        payload["assigned_interactions"] = [
            item.model_dump(mode="json") for item in assigned_interactions
        ]

    instructions = [
        f"Author section {section.section_id!r} ({section.title!r}) as a SectionDraft JSON object.",
    ]
    if assigned_interactions:
        placeholders = ", ".join(
            f"{{{{interaction:{item.component_id}}}}} (placement={item.placement})"
            for item in assigned_interactions
        )
        instructions.append(
            f"Include each interaction placeholder in markdown with lead-in and follow-up prose: "
            f"{placeholders}. Never write HTML or JavaScript code."
        )
    if repair_feedback or existing_markdown is not None:
        payload["repair_feedback"] = repair_feedback
        if existing_markdown is not None:
            payload["existing_markdown"] = existing_markdown
        instructions.append(
            "Revise the existing section draft to resolve repair_feedback while preserving "
            "consistency with prior_summaries and running_example."
        )

    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"{' '.join(instructions)}\nContext:\n{body}"


def _state_section_markdown(state_drafts: Any, section_id: str) -> str | None:
    if not isinstance(state_drafts, dict):
        return None
    draft = _coerce_model(state_drafts.get(section_id), SectionDraft)
    return draft.markdown if draft is not None else None


def make_author_node(
    chat_model: BaseChatModel | None,
    artifact_root: Path,
) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]:
    """Build the Stage 3A LangGraph node for serial section authoring and assessment."""

    async def author_node(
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

        research_brief = _coerce_model(
            state.get("research_brief"), ResearchBrief
        ) or store.load_json("research_brief.json", ResearchBrief)
        frozen_env = state.get("frozen_env", "")
        pending_repair = state.get("pending_repair")
        revision_round = int(state.get("revision_round", 0))
        state_drafts = state.get("section_drafts")

        configurable = (config or {}).get("configurable", {})
        on_progress: ProgressCallback | None = (
            configurable.get("on_progress") if isinstance(configurable, dict) else None
        )
        raw_thread_id = (
            configurable.get("thread_id") if isinstance(configurable, dict) else None
        )
        base_thread_id = str(raw_thread_id or f"{book_id}:{chapter_key}")

        repair_section_ids, _, repair_feedback = _resolve_repair_targets(
            pending_repair, chapter_script
        )

        section_drafts: dict[str, SectionDraft] = {}
        prior_summaries: list[dict[str, str]] = []

        for section in chapter_script.sections:
            artifact_name = f"sections/{section.section_id}.json"
            persisted = store.load_json(artifact_name, SectionDraft)
            needs_repair = section.section_id in repair_section_ids

            if persisted is not None and not needs_repair:
                section_drafts[section.section_id] = persisted
                prior_summaries.append(
                    {
                        "section_id": persisted.section_id,
                        "title": persisted.title,
                        "summary_for_next": persisted.summary_for_next,
                    }
                )
                continue

            existing_markdown = (
                persisted.markdown
                if persisted is not None
                else _state_section_markdown(state_drafts, section.section_id)
            )
            assigned_interactions = [
                item
                for item in chapter_script.interactions
                if item.section_id == section.section_id
            ]
            prompt = _build_section_prompt(
                chapter_script=chapter_script,
                section=section,
                prior_summaries=prior_summaries,
                research_brief=research_brief,
                assigned_interactions=assigned_interactions,
                editorial_request=state.get("editorial_request"),
                repair_feedback=repair_feedback if needs_repair else "",
                existing_markdown=existing_markdown if needs_repair else None,
            )

            actor = f"LeadAuthor:{section.section_id}"
            spec = StageAgentSpec(
                stage="author",
                actor=actor,
                system_prompt=_LEAD_AUTHOR_SYSTEM_PROMPT,
                tools=[],
                max_iterations=3,
            )
            agent = build_stage_agent(
                spec,
                chat_model=chat_model,
                checkpointer=InMemorySaver(),
            )
            thread_id = _subthread_id(
                base_thread_id, f"author:{section.section_id}:{revision_round}"
            )
            result = await run_stage_agent(
                agent,
                prompt,
                stage="author",
                actor=actor,
                thread_id=thread_id,
                frozen_env=frozen_env,
                on_progress=on_progress,
                max_iterations=spec.max_iterations,
            )
            raw_text = str(result.get("output_text") or "")
            try:
                draft = _parse_section_draft(raw_text, section=section)
            except (ValidationError, ValueError) as exc:
                retry_prompt = (
                    f"Your previous response failed SectionDraft validation:\n{exc}\n\n"
                    "Return ONLY a valid SectionDraft JSON object fixing these errors."
                )
                retry_result = await run_stage_agent(
                    agent,
                    retry_prompt,
                    stage="author",
                    actor=actor,
                    thread_id=thread_id,
                    frozen_env="",
                    on_progress=on_progress,
                    max_iterations=spec.max_iterations,
                )
                draft = _parse_section_draft(
                    str(retry_result.get("output_text") or ""),
                    section=section,
                )

            store.save_json(artifact_name, draft)
            section_drafts[section.section_id] = draft
            prior_summaries.append(
                {
                    "section_id": draft.section_id,
                    "title": draft.title,
                    "summary_for_next": draft.summary_for_next,
                }
            )

        return {
            "section_drafts": section_drafts,
            "assessment": {},
            "pending_repair": None,
        }

    return author_node
