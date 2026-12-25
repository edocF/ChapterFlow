"""Stage 1: 4-track parallel web research and ResearchBrief synthesis."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from chapterflow.agent.tools.filesystem import ReadFileTool
from chapterflow.authoring.artifacts import (
    ArtifactStore,
)
from chapterflow.authoring.models import (
    AuthoringState,
    BlueprintChapter,
    BookBlueprint,
    ResearchBrief,
    ResearchFinding,
)
from chapterflow.authoring.stage_agent import (
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.config.schema import ToolFoldingConfig
from chapterflow.runtime.events import ProgressCallback
from chapterflow.sandbox.manager import SandboxManager

RESEARCH_TRACKS: tuple[str, ...] = (
    "primary_docs",
    "pedagogy",
    "real_cases",
    "misconceptions",
)

_TRACK_SYSTEM_PROMPTS: dict[str, str] = {
    "primary_docs": (
        "Track: primary_docs\n"
        "You are a primary documentation and specification researcher for a practical technical tutorial.\n"
        "Use web_search and web_fetch (when provided) to verify authoritative docs, specs, "
        "primary definitions and versions applicable to the example.\n"
        "Return concise JSON with verified notes, exact quotes, applicability conditions, and URLs."
    ),
    "pedagogy": (
        "Track: pedagogy\n"
        "You are a pedagogical research specialist for a practical technical tutorial.\n"
        "Use web_search and web_fetch (when provided) to find classic tutorial explanations, "
        "mental models, analogies, and effective teaching sequences.\n"
        "Return concise JSON with verified notes, teaching analogies, applicability conditions, and URLs."
    ),
    "real_cases": (
        "Track: real_cases\n"
        "You are a real-world engineering and case-study researcher for a practical technical tutorial.\n"
        "Use web_search and web_fetch (when provided) to find real engineering, business, or "
        "practical scenarios, concrete data, and counter-intuitive cases.\n"
        "Return one reusable example where practical with input, expected output, and assumptions. Label fictional data."
    ),
    "misconceptions": (
        "Track: misconceptions\n"
        "You are a misconceptions and counter-example researcher for a practical technical tutorial.\n"
        "Use web_search and web_fetch (when provided) to identify beginner pitfalls, "
        "confused concept pairs, and false assumptions.\n"
        "Return concise JSON with verified notes, misconceptions, failure conditions, and URLs."
    ),
}

_SUPPLEMENTAL_SYSTEM_PROMPT = (
    "Track: supplemental\n"
    "You are performing targeted supplemental research to close specific review gaps for a textbook chapter.\n"
    "Use web_search and web_fetch (when provided) to verify the requested queries and feedback.\n"
    "Return concise JSON with verified findings, exact quotes, applicability conditions, and URLs."
)

_SYNTHESIZER_SYSTEM_PROMPT = (
    "Synthesize multi-track research into a structured ResearchBrief JSON object.\n"
    "Output ONLY valid JSON matching the ResearchBrief schema:\n"
    "{\n"
    '  "chapter_key": "string",\n'
    '  "findings": [\n'
    '    {"track": "string", "claim": "string", "quote": "string", "url": "string", "applicability": "string"}\n'
    "  ],\n"
    '  "analogies": ["string"],\n'
    '  "case_studies": ["string"],\n'
    '  "misconceptions": ["string"],\n'
    '  "evidence_gaps": ["string"]\n'
    "}\n"
    "Map evidence to claims relevant to the chapter. Preserve any reported partial_gaps in evidence_gaps. Do not fabricate URLs or quotes."
)


def _subthread_id(base: str, suffix: str) -> str:
    candidate = f"{base}:{suffix}"
    if len(candidate) <= 255:
        return candidate
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]
    max_suffix = 255 - len(digest) - 1
    return f"{digest}:{suffix[:max_suffix]}"


def _coerce_blueprint(raw: Any) -> BookBlueprint | None:
    if raw is None:
        return None
    if isinstance(raw, BookBlueprint):
        return raw
    if isinstance(raw, dict):
        return BookBlueprint.model_validate(raw)
    return None


def _coerce_brief(raw: Any) -> ResearchBrief | None:
    if raw is None:
        return None
    if isinstance(raw, ResearchBrief):
        return raw
    if isinstance(raw, dict):
        return ResearchBrief.model_validate(raw)
    return None


def _find_chapter(blueprint: BookBlueprint | None, chapter_key: str) -> BlueprintChapter | None:
    if blueprint is None:
        return None
    for chapter in blueprint.chapters:
        if chapter.chapter_key == chapter_key:
            return chapter
    return None


def _chapter_context_payload(
    *,
    book_id: str,
    chapter_key: str,
    blueprint: BookBlueprint | None,
    chapter: BlueprintChapter | None,
    feedback_summary: str | None,
) -> dict[str, Any]:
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
    return payload


def _build_track_prompt(
    track: str,
    *,
    context: dict[str, Any],
) -> str:
    body = json.dumps({"track": track, **context}, ensure_ascii=False, indent=2)
    return f"Conduct focused research for track '{track}'.\nContext:\n{body}"


def _build_supplemental_prompt(
    *,
    context: dict[str, Any],
    pending_repair: dict[str, Any],
    existing_brief: ResearchBrief | None,
) -> str:
    queries = (
        pending_repair.get("queries")
        or pending_repair.get("supplemental_queries")
        or pending_repair.get("research_queries")
        or []
    )
    payload: dict[str, Any] = {
        **context,
        "repair_feedback": pending_repair.get("feedback", ""),
        "supplemental_queries": list(queries) if isinstance(queries, Sequence) and not isinstance(queries, str) else [queries],
    }
    if existing_brief is not None:
        payload["existing_evidence_gaps"] = list(existing_brief.evidence_gaps)
        payload["existing_findings_count"] = len(existing_brief.findings)
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"Conduct targeted supplemental research to address the review feedback.\nContext:\n{body}"


def _build_synthesizer_prompt(
    *,
    context: dict[str, Any],
    track_outputs: dict[str, str],
    partial_gaps: list[str],
    repair_feedback: str | None = None,
) -> str:
    ordered_tracks = {
        track: track_outputs[track]
        for track in RESEARCH_TRACKS
        if track in track_outputs
    }
    for key, value in track_outputs.items():
        if key not in ordered_tracks:
            ordered_tracks[key] = value
    payload: dict[str, Any] = {
        **context,
        "track_outputs": ordered_tracks,
        "partial_gaps": list(partial_gaps),
    }
    if repair_feedback:
        payload["repair_feedback"] = repair_feedback
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"Synthesize the research outputs into a single ResearchBrief JSON.\nInput:\n{body}"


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


def _format_failure_reason(exc: BaseException) -> str:
    detail = str(exc).strip()
    name = type(exc).__name__
    return f"{name}: {detail}" if detail else name


def _dedupe_strs(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _is_research_repair(pending_repair: Any) -> bool:
    if not isinstance(pending_repair, dict) or not pending_repair:
        return False
    target_stage = pending_repair.get("target_stage") or pending_repair.get("stage")
    if target_stage is not None:
        return target_stage == "research"
    return any(
        key in pending_repair
        for key in ("queries", "supplemental_queries", "research_queries")
    )


def _preserve_partial_gaps(
    brief: ResearchBrief,
    partial_gap_items: Sequence[tuple[str, str]],
) -> ResearchBrief:
    gaps = list(brief.evidence_gaps)
    for label, gap_text in partial_gap_items:
        if not any(label in existing for existing in gaps):
            gaps.append(gap_text)
    return brief.model_copy(update={"evidence_gaps": _dedupe_strs(gaps)})


def _merge_research_briefs(
    base: ResearchBrief | None,
    addition: ResearchBrief,
    partial_gap_items: Sequence[tuple[str, str]],
    *,
    chapter_key: str,
) -> ResearchBrief:
    if base is None:
        normalized = addition if addition.chapter_key else addition.model_copy(
            update={"chapter_key": chapter_key}
        )
        return _preserve_partial_gaps(normalized, partial_gap_items)

    seen_findings: set[tuple[str, str, str]] = set()
    merged_findings: list[ResearchFinding] = []
    for item in [*base.findings, *addition.findings]:
        key = (item.track, item.claim, item.url)
        if key not in seen_findings:
            seen_findings.add(key)
            merged_findings.append(item)

    merged = ResearchBrief(
        chapter_key=base.chapter_key or addition.chapter_key or chapter_key,
        findings=merged_findings,
        analogies=_dedupe_strs([*base.analogies, *addition.analogies]),
        case_studies=_dedupe_strs([*base.case_studies, *addition.case_studies]),
        misconceptions=_dedupe_strs([*base.misconceptions, *addition.misconceptions]),
        evidence_gaps=_dedupe_strs([*base.evidence_gaps, *addition.evidence_gaps]),
    )
    return _preserve_partial_gaps(merged, partial_gap_items)


async def _synthesize_brief(
    *,
    chat_model: BaseChatModel | None,
    prompt: str,
    chapter_key: str,
    thread_id: str,
    frozen_env: str,
    on_progress: ProgressCallback | None,
) -> ResearchBrief:
    spec = StageAgentSpec(
        stage="research",
        actor="ResearchSynthesizer",
        system_prompt=_SYNTHESIZER_SYSTEM_PROMPT,
        tools=[],
        max_iterations=3,
    )
    agent = build_stage_agent(
        spec,
        chat_model=chat_model,
        checkpointer=InMemorySaver(),
    )
    result = await run_stage_agent(
        agent,
        prompt,
        stage="research",
        actor=spec.actor,
        thread_id=thread_id,
        frozen_env=frozen_env,
        on_progress=on_progress,
        max_iterations=spec.max_iterations,
    )
    raw_text = _strip_markdown_fences(str(result.get("output_text") or ""))
    try:
        brief = ResearchBrief.model_validate_json(raw_text)
    except (ValidationError, ValueError) as exc:
        retry_prompt = (
            f"Your previous response was not valid ResearchBrief JSON ({exc}). "
            "Return ONLY valid JSON matching the ResearchBrief schema, with no extra prose."
        )
        retry_result = await run_stage_agent(
            agent,
            retry_prompt,
            stage="research",
            actor=spec.actor,
            thread_id=thread_id,
            frozen_env="",
            on_progress=on_progress,
            max_iterations=spec.max_iterations,
        )
        retry_text = _strip_markdown_fences(str(retry_result.get("output_text") or ""))
        brief = ResearchBrief.model_validate_json(retry_text)

    if not brief.chapter_key:
        brief = brief.model_copy(update={"chapter_key": chapter_key})
    return brief


def make_research_node(
    chat_model: BaseChatModel | None,
    search_tool: BaseTool | None,
    fetch_tool: BaseTool | None,
    artifact_root: Path,
    *,
    sandbox: SandboxManager | None = None,
    tool_folding: ToolFoldingConfig | None = None,
    track_timeout_seconds: float = 90.0,
) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]:
    """Build the Stage 1 LangGraph node performing 4-track parallel research and synthesis."""
    web_tools: list[BaseTool] = [t for t in (search_tool, fetch_tool) if t is not None]
    use_sandbox_mw = sandbox is not None
    track_tools: list[BaseTool] = (
        [*web_tools, ReadFileTool(manager=sandbox)] if sandbox is not None else list(web_tools)
    )

    async def research_node(
        state: AuthoringState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        book_id = state.get("book_id")
        chapter_key = state.get("chapter_key")
        if not book_id or not chapter_key:
            raise ValueError("AuthoringState requires non-empty 'book_id' and 'chapter_key'")
        frozen_env = state.get("frozen_env", "")
        feedback_summary = state.get("editorial_request")
        blueprint = _coerce_blueprint(state.get("blueprint"))
        chapter = _find_chapter(blueprint, chapter_key)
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
        existing_brief = store.load_json("research_brief.json", ResearchBrief)
        is_repair = _is_research_repair(pending_repair)

        if existing_brief is not None and not is_repair:
            return {
                "research_brief": existing_brief,
                "current_stage": "architect",
                "pending_repair": None,
            }

        context = _chapter_context_payload(
            book_id=book_id,
            chapter_key=chapter_key,
            blueprint=blueprint,
            chapter=chapter,
            feedback_summary=feedback_summary,
        )

        if is_repair:
            assert isinstance(pending_repair, dict)
            supp_spec = StageAgentSpec(
                stage="research",
                actor="SupplementalResearcher",
                system_prompt=_SUPPLEMENTAL_SYSTEM_PROMPT,
                tools=track_tools,
                max_iterations=8,
                use_sandbox=use_sandbox_mw,
                use_web_results=use_sandbox_mw,
                use_tool_folding=False,
            )
            supp_agent = build_stage_agent(
                supp_spec,
                chat_model=chat_model,
                sandbox=sandbox,
                tool_folding=tool_folding,
                checkpointer=InMemorySaver(),
            )
            supp_prompt = _build_supplemental_prompt(
                context=context,
                pending_repair=pending_repair,
                existing_brief=existing_brief,
            )
            supp_outputs: dict[str, str] = {}
            partial_gap_items: list[tuple[str, str]] = []
            try:
                async with asyncio.timeout(track_timeout_seconds):
                    supp_res = await run_stage_agent(
                        supp_agent,
                        supp_prompt,
                        stage="research",
                        actor=supp_spec.actor,
                        thread_id=_subthread_id(
                            base_thread_id, f"research:supplemental:{revision_round}"
                        ),
                        frozen_env=frozen_env,
                        on_progress=on_progress,
                        max_iterations=supp_spec.max_iterations,
                    )
                supp_text = str(supp_res.get("output_text") or "").strip()
                if not supp_text:
                    raise ValueError("empty output")
                supp_outputs["supplemental"] = supp_text
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                partial_gap_items.append(
                    (
                        "supplemental",
                        f"Supplemental research incomplete ({_format_failure_reason(exc)})",
                    )
                )

            base_brief = existing_brief or _coerce_brief(state.get("research_brief"))
            if supp_outputs:
                synth_prompt = _build_synthesizer_prompt(
                    context=context,
                    track_outputs=supp_outputs,
                    partial_gaps=[gap for _, gap in partial_gap_items],
                    repair_feedback=str(pending_repair.get("feedback") or ""),
                )
                addition = await _synthesize_brief(
                    chat_model=chat_model,
                    prompt=synth_prompt,
                    chapter_key=chapter_key,
                    thread_id=_subthread_id(
                        base_thread_id, f"research:synthesizer:repair:{revision_round}"
                    ),
                    frozen_env=frozen_env,
                    on_progress=on_progress,
                )
            else:
                addition = ResearchBrief(
                    chapter_key=chapter_key,
                    findings=[],
                    analogies=[],
                    case_studies=[],
                    misconceptions=[],
                    evidence_gaps=[],
                )

            brief = _merge_research_briefs(
                base_brief,
                addition,
                partial_gap_items,
                chapter_key=chapter_key,
            )
            store.save_json("research_brief.json", brief)
            return {
                "research_brief": brief,
                "current_stage": "architect",
                "pending_repair": None,
            }

        async def _run_track(track: str) -> tuple[str, str]:
            spec = StageAgentSpec(
                stage="research",
                actor=f"Researcher:{track}",
                system_prompt=_TRACK_SYSTEM_PROMPTS[track],
                tools=track_tools,
                max_iterations=8,
                use_sandbox=use_sandbox_mw,
                use_web_results=use_sandbox_mw,
                use_tool_folding=False,
            )
            agent = build_stage_agent(
                spec,
                chat_model=chat_model,
                sandbox=sandbox,
                tool_folding=tool_folding,
                checkpointer=InMemorySaver(),
            )
            prompt = _build_track_prompt(track, context=context)
            async with asyncio.timeout(track_timeout_seconds):
                res = await run_stage_agent(
                    agent,
                    prompt,
                    stage="research",
                    actor=spec.actor,
                    thread_id=_subthread_id(base_thread_id, f"research:{track}"),
                    frozen_env=frozen_env,
                    on_progress=on_progress,
                    max_iterations=spec.max_iterations,
                )
            output_text = str(res.get("output_text") or "").strip()
            if not output_text:
                raise ValueError("empty output")
            return track, output_text

        raw_results = await asyncio.gather(
            *[_run_track(track) for track in RESEARCH_TRACKS],
            return_exceptions=True,
        )
        for res in raw_results:
            if isinstance(res, asyncio.CancelledError):
                raise res

        track_outputs: dict[str, str] = {}
        partial_gap_items = []
        for track, res in zip(RESEARCH_TRACKS, raw_results, strict=True):
            if isinstance(res, BaseException):
                partial_gap_items.append(
                    (
                        track,
                        f"Track {track} incomplete ({_format_failure_reason(res)})",
                    )
                )
            else:
                _, output_text = res
                track_outputs[track] = output_text

        synth_prompt = _build_synthesizer_prompt(
            context=context,
            track_outputs=track_outputs,
            partial_gaps=[gap for _, gap in partial_gap_items],
        )
        synthesized = await _synthesize_brief(
            chat_model=chat_model,
            prompt=synth_prompt,
            chapter_key=chapter_key,
            thread_id=_subthread_id(base_thread_id, "research:synthesizer"),
            frozen_env=frozen_env,
            on_progress=on_progress,
        )
        brief = _preserve_partial_gaps(synthesized, partial_gap_items)
        store.save_json("research_brief.json", brief)
        return {
            "research_brief": brief,
            "current_stage": "architect",
            "pending_repair": None,
        }

    return research_node
