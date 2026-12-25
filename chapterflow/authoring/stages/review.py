"""Stage 5: Dual-critic blind review gate, targeted repair routing, and tiered cap fallback."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, cast

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.authoring.artifacts import (
    ArtifactStore,
)
from chapterflow.authoring.compiler import (
    assemble_candidate_chapter,
    compile_candidate_package,
)
from chapterflow.authoring.models import (
    AuthoringState,
    BookBlueprint,
    ChapterScript,
    InteractiveArtifact,
    ResearchBrief,
    ReviewFinding,
    ReviewReport,
    SectionDraft,
)
from chapterflow.authoring.render_worker import RenderResult
from chapterflow.authoring.stage_agent import (
    InspectLocalRenderTool,
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.runtime.events import ProgressCallback

_MAX_REVISION_ROUNDS = 2

AuthoringTargetStage = Literal["research", "architect", "author", "interactive"]
ReviewRoute = Literal["research", "architect", "author", "interactive", "publish", "halt"]
PublicationDecision = Literal["publish", "degrade_and_publish", "halt", "revise"]

_UPSTREAM_STAGE_PRIORITY: tuple[AuthoringTargetStage, ...] = (
    "research",
    "architect",
    "author",
    "interactive",
)

_READER_SYSTEM_PROMPT = (
    "You are the ContentEditor for technical tutorials. Check material factual errors, contradictions in the main example, "
    "and missing steps that prevent the promised result. A blocker requires an exact location, "
    "reproducible evidence and an explanation of why the core tutorial cannot be used. "
    "Simple or absent exercises, prose length, unfamiliar terms and optional improvements are suggestions. "
    "For blockers specify category core_error, unusable_example or missing_deliverable and evidence. "
    "Do not attempt tests or infer reader ability. Return an empty list when no finding is warranted.\n"
    "Output ONLY a valid JSON object:\n"
    "   {\n"
    '     "findings": [\n'
    "       {\n"
    '         "critic": "reader",\n'
    '         "severity": "blocker" | "suggestion",\n'
    '         "target_stage": "research" | "architect" | "author" | "interactive",\n'
    '         "target_id": "<section_id or component_id>",\n'
    '         "category": "string", "evidence": "string", "message": "string"\n'
    "       }\n"
    "     ]\n"
    "   }"
)

_VISUAL_SYSTEM_PROMPT = (
    "You are the VisualLayoutCritic blind reviewer for an interactive technical textbook.\n"
    "Inspect the rendered full-chapter light/dark screenshots (using inspect_render_image on the\n"
    "provided screenshot paths), console_errors, page_errors, interactive_artifacts status, and\n"
    "the candidate_chapter layout structure.\n"
    "Check for: overflow/clipping, broken dark/light theme contrast, console/page runtime\n"
    "errors that prevent using the chapter. For blockers specify category render_failure and "
    "evidence from an actual observed failure that prevents reading or using a required example. "
    "Dense text, missing visuals, widget placement and unavailable screenshots are suggestions.\n"
    "Output ONLY a valid JSON object:\n"
    "{\n"
    '  "findings": [\n'
    "    {\n"
    '      "critic": "visual",\n'
    '      "severity": "blocker" | "suggestion",\n'
    '      "target_stage": "interactive" | "author",\n'
    '      "target_id": "<component_id or section_id>",\n'
    '      "category": "string", "evidence": "string", "message": "string"\n'
    "    }\n"
    "  ]\n"
    "}"
)

_ANSWER_EXACT_KEYS = frozenset(
    {
        "answer",
        "answers",
        "answer_key",
        "answer_keys",
        "correct",
        "correct_answer",
        "correct_answers",
        "correct_choice",
        "correct_choices",
        "correct_index",
        "correct_indices",
        "correct_item_ids",
        "correct_option",
        "correct_options",
        "correct_option_id",
        "correct_option_ids",
        "correct_pairs",
        "diagnostic",
        "diagnostics",
        "diagnostic_explanation",
        "diagnostic_explanations",
        "diagnostic_hint",
        "diagnostic_hints",
        "distractor_explanations",
        "explanation",
        "explanations",
        "grading_rubric",
        "grading_rubrics",
        "hint",
        "hints",
        "is_correct",
        "key",
        "rationale",
        "rubric",
        "rubrics",
        "solution",
        "solutions",
        "wrong_answer_explanations",
    }
)

_ANSWER_KEY_PREFIXES = ("correct_", "diagnostic_", "rubric_", "answer_", "grading_")
_ANSWER_KEY_SUFFIXES = ("_answer", "_answers", "_rubric", "_rubrics", "_hint", "_hints")
_QUESTION_BLOCK_TYPES = frozenset(
    {"ChoiceQuestion", "OrderingTask", "MatchingTask", "ShortAnswer", "SynthesisTask", "Hint"}
)


class _JsonDictDoc(BaseModel):
    model_config = ConfigDict(extra="allow")


class _ReaderFinding(BaseModel):
    critic: Literal["reader"] = "reader"
    severity: Literal["blocker", "suggestion"]
    target_stage: AuthoringTargetStage
    target_id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    category: str = ""
    evidence: str = ""


class _ReaderCriticOutput(BaseModel):
    findings: list[_ReaderFinding] = Field(default_factory=list)
    transfer_passed: bool | None = None


class _VisualFinding(BaseModel):
    critic: Literal["visual"] = "visual"
    severity: Literal["blocker", "suggestion"]
    target_stage: Literal["interactive", "author"]
    target_id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    category: str = ""
    evidence: str = ""


class _VisualCriticOutput(BaseModel):
    findings: list[_VisualFinding] = Field(default_factory=list)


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


def _is_grading_key(key: str) -> bool:
    lowered = key.lower()
    return (
        lowered in _ANSWER_EXACT_KEYS
        or lowered.startswith(_ANSWER_KEY_PREFIXES)
        or lowered.endswith(_ANSWER_KEY_SUFFIXES)
    )


def _strip_grading_fields_recursive(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: _strip_grading_fields_recursive(v)
            for k, v in value.items()
            if not _is_grading_key(str(k))
        }
    if isinstance(value, list):
        return [_strip_grading_fields_recursive(item) for item in value]
    return value


def _strip_assessment_answers(candidate_chapter: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy candidate_chapter and remove grading answer keys, rubrics, and hints."""
    stripped = copy.deepcopy(candidate_chapter)
    for top_key in list(stripped.keys()):
        if _is_grading_key(str(top_key)) or top_key == "assessment_draft":
            stripped.pop(top_key, None)

    if "assessment" in stripped:
        stripped["assessment"] = _strip_grading_fields_recursive(stripped["assessment"])

    sections = stripped.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            blocks = section.get("blocks")
            if not isinstance(blocks, list):
                continue
            sanitized_blocks: list[Any] = []
            for block in blocks:
                if not isinstance(block, dict):
                    sanitized_blocks.append(block)
                    continue
                if block.get("type") == "Hint":
                    continue
                if (
                    block.get("type") in _QUESTION_BLOCK_TYPES
                    or "questions" in block
                    or "assessment" in block
                ):
                    sanitized_blocks.append(_strip_grading_fields_recursive(block))
                else:
                    sanitized_blocks.append(block)
            section["blocks"] = sanitized_blocks

    return stripped


def _block_component_id(block: dict[str, Any]) -> str | None:
    cid = block.get("component_id") or block.get("interaction_id")
    return cid if isinstance(cid, str) and cid else None


def _build_layout_summary(candidate_chapter: dict[str, Any]) -> dict[str, Any]:
    sections_summary: list[dict[str, Any]] = []
    raw_sections = candidate_chapter.get("sections")
    if isinstance(raw_sections, list):
        for sec in raw_sections:
            if not isinstance(sec, dict):
                continue
            blocks_summary: list[dict[str, Any]] = []
            raw_blocks = sec.get("blocks")
            if isinstance(raw_blocks, list):
                for block in raw_blocks:
                    if not isinstance(block, dict):
                        continue
                    entry: dict[str, Any] = {"type": block.get("type")}
                    cid = _block_component_id(block)
                    if cid is not None:
                        entry["component_id"] = cid
                    if block.get("title"):
                        entry["title"] = block["title"]
                    if "verification_passed" in block:
                        entry["verification_passed"] = block["verification_passed"]
                    if block.get("issues"):
                        entry["issues"] = list(block["issues"])
                    if isinstance(block.get("content"), str):
                        entry["content_length"] = len(block["content"])
                    blocks_summary.append(entry)
            sections_summary.append(
                {
                    "section_id": sec.get("section_id"),
                    "title": sec.get("title"),
                    "lead_question": sec.get("lead_question"),
                    "mental_model": sec.get("mental_model"),
                    "blocks": blocks_summary,
                }
            )
    return {
        "schema_version": candidate_chapter.get("schema_version"),
        "title": candidate_chapter.get("title"),
        "takeaway_checklist": candidate_chapter.get("takeaway_checklist", []),
        "sections": sections_summary,
    }


def _load_section_drafts(
    state: AuthoringState,
    store: ArtifactStore,
    chapter_script: ChapterScript | None,
) -> dict[str, SectionDraft]:
    drafts: dict[str, SectionDraft] = {}
    raw_state = state.get("section_drafts")
    if isinstance(raw_state, dict):
        for sid, item in raw_state.items():
            coerced = _coerce_model(item, SectionDraft)
            if coerced is not None:
                drafts[str(sid)] = coerced
    if chapter_script is not None:
        for section in chapter_script.sections:
            if section.section_id not in drafts:
                loaded = store.load_json(f"sections/{section.section_id}.json", SectionDraft)
                if loaded is not None:
                    drafts[section.section_id] = loaded
    return drafts


def _load_interactive_artifacts(
    state: AuthoringState,
    store: ArtifactStore,
    chapter_script: ChapterScript | None,
) -> dict[str, InteractiveArtifact]:
    artifacts: dict[str, InteractiveArtifact] = {}
    raw_state = state.get("interactive_artifacts")
    if isinstance(raw_state, dict):
        for cid, item in raw_state.items():
            coerced = _coerce_model(item, InteractiveArtifact)
            if coerced is not None:
                artifacts[str(cid)] = coerced
    if chapter_script is not None:
        for spec in chapter_script.interactions:
            if spec.component_id not in artifacts:
                loaded = store.load_json(
                    f"interactive/{spec.component_id}.json", InteractiveArtifact
                )
                if loaded is not None:
                    artifacts[spec.component_id] = loaded
    return artifacts


def _known_section_ids(
    chapter_script: ChapterScript | None,
    candidate_chapter: dict[str, Any],
) -> list[str]:
    ordered: list[str] = []
    if chapter_script is not None:
        ordered.extend(sec.section_id for sec in chapter_script.sections)
    raw_sections = candidate_chapter.get("sections")
    if isinstance(raw_sections, list):
        for sec in raw_sections:
            if isinstance(sec, dict):
                sid = sec.get("section_id")
                if isinstance(sid, str) and sid and sid not in ordered:
                    ordered.append(sid)
    return ordered


def _known_component_ids(
    chapter_script: ChapterScript | None,
    interactive_artifacts: dict[str, InteractiveArtifact],
    candidate_chapter: dict[str, Any],
) -> set[str]:
    known: set[str] = set(interactive_artifacts.keys())
    if chapter_script is not None:
        known.update(spec.component_id for spec in chapter_script.interactions)
    raw_sections = candidate_chapter.get("sections")
    if isinstance(raw_sections, list):
        for sec in raw_sections:
            if not isinstance(sec, dict):
                continue
            raw_blocks = sec.get("blocks")
            if not isinstance(raw_blocks, list):
                continue
            for block in raw_blocks:
                if isinstance(block, dict):
                    cid = _block_component_id(block)
                    if cid is not None:
                        known.add(cid)
    return known


def _parse_reader_output(raw_text: str) -> tuple[list[ReviewFinding], bool | None]:
    cleaned = _strip_markdown_fences(raw_text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("ContentEditor output must be a JSON object")
    raw_findings = data.get("findings")
    if isinstance(raw_findings, list):
        normalized_findings = []
        for item in raw_findings:
            if isinstance(item, dict) and "critic" not in item:
                normalized_findings.append({"critic": "reader", **item})
            else:
                normalized_findings.append(item)
        data = {**data, "findings": normalized_findings}
    parsed = _ReaderCriticOutput.model_validate(data)
    findings = [
        ReviewFinding(
            critic="reader",
            severity="blocker" if (
                item.severity == "blocker" and item.target_id != "assessment"
                and item.category in {"core_error", "unusable_example", "missing_deliverable"}
                and item.evidence.strip()
            ) else "suggestion",
            target_stage=item.target_stage,
            target_id=item.target_id,
            message=f"{item.message}\nEvidence: {item.evidence}" if item.evidence else item.message,
        )
        for item in parsed.findings
    ]
    return findings, parsed.transfer_passed


def _parse_visual_output(raw_text: str) -> list[ReviewFinding]:
    cleaned = _strip_markdown_fences(raw_text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("VisualLayoutCritic output must be a JSON object")
    raw_findings = data.get("findings")
    if isinstance(raw_findings, list):
        normalized_findings = []
        for item in raw_findings:
            if isinstance(item, dict) and "critic" not in item:
                normalized_findings.append({"critic": "visual", **item})
            else:
                normalized_findings.append(item)
        data = {**data, "findings": normalized_findings}
    parsed = _VisualCriticOutput.model_validate(data)
    return [
        ReviewFinding(
            critic="visual",
            severity="blocker" if (
                item.severity == "blocker" and item.category == "render_failure"
                and item.evidence.strip()
            ) else "suggestion",
            target_stage=item.target_stage,
            target_id=item.target_id,
            message=f"{item.message}\nEvidence: {item.evidence}" if item.evidence else item.message,
        )
        for item in parsed.findings
    ]


def _append_deterministic_render_blocker(
    visual_findings: list[ReviewFinding],
    *,
    render_res: RenderResult,
    known_component_ids: set[str],
    interactive_artifacts: dict[str, InteractiveArtifact],
    known_section_ids: list[str],
) -> list[ReviewFinding]:
    render_errors = render_res.page_errors
    if not render_errors:
        return visual_findings
    if any(f.critic == "visual" and f.severity == "blocker" for f in visual_findings):
        return visual_findings

    joined_errors = "; ".join(render_errors)
    target_stage: Literal["interactive", "author"] = "author"
    target_id = known_section_ids[0] if known_section_ids else "chapter"

    for cid in sorted(known_component_ids):
        if cid in joined_errors:
            target_stage = "interactive"
            target_id = cid
            break
    else:
        for cid in sorted(interactive_artifacts):
            if not interactive_artifacts[cid].verification_passed:
                target_stage = "interactive"
                target_id = cid
                break

    return [
        *visual_findings,
        ReviewFinding(
            critic="visual",
            severity="blocker",
            target_stage=target_stage,
            target_id=target_id,
            message=f"Render runtime errors detected: {joined_errors}",
        ),
    ]


def _degrade_failing_widgets(
    candidate_chapter: dict[str, Any],
    *,
    blockers: list[ReviewFinding],
    interactive_artifacts: dict[str, InteractiveArtifact],
    chapter_script: ChapterScript | None,
) -> dict[str, Any]:
    degraded = copy.deepcopy(candidate_chapter)
    failing_ids: set[str] = {
        b.target_id for b in blockers if b.target_stage == "interactive"
    }
    for cid, art in interactive_artifacts.items():
        if not art.verification_passed:
            failing_ids.add(cid)

    spec_by_id = (
        {spec.component_id: spec for spec in chapter_script.interactions}
        if chapter_script is not None
        else {}
    )
    blocker_msgs: dict[str, list[str]] = {}
    for b in blockers:
        if b.target_stage == "interactive":
            blocker_msgs.setdefault(b.target_id, []).append(b.message)

    sections = degraded.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            blocks = section.get("blocks")
            if not isinstance(blocks, list):
                continue
            updated_blocks: list[Any] = []
            for block in blocks:
                if not isinstance(block, dict):
                    updated_blocks.append(block)
                    continue
                is_interactive_block = block.get("type") in {
                    "InteractiveSimulator",
                    "InteractiveScenario",
                }
                cid = _block_component_id(block)
                should_degrade = False
                if is_interactive_block:
                    if cid is not None and cid in failing_ids:
                        should_degrade = True
                    elif block.get("verification_passed") is False:
                        should_degrade = True
                        if cid is not None:
                            failing_ids.add(cid)
                if not should_degrade:
                    updated_blocks.append(block)
                    continue

                comp_label = cid or "interactive"
                spec = spec_by_id.get(comp_label)
                title = str(
                    block.get("title") or (spec.title if spec is not None else comp_label)
                )
                insight = spec.expected_insight if spec is not None else ""
                reasons = blocker_msgs.get(comp_label, [])
                parts = [
                    f"Interactive component '{comp_label}' could not pass verification "
                    "and has been degraded to a static summary."
                ]
                if insight:
                    parts.append(f"Key takeaway: {insight}")
                if reasons:
                    parts.append(f"Reported issue: {'; '.join(reasons)}")
                updated_blocks.append(
                    {
                        "type": "PitfallBox",
                        "title": f"Interactive Fallback: {title}",
                        "content": " ".join(parts),
                        "degraded_from": comp_label,
                    }
                )
            section["blocks"] = updated_blocks

    raw_warnings = degraded.get("warnings")
    warnings: list[str] = list(raw_warnings) if isinstance(raw_warnings, list) else []
    for cid in sorted(failing_ids):
        warning_msg = (
            f"Interactive component '{cid}' failed verification after "
            f"{_MAX_REVISION_ROUNDS} revision rounds and was degraded to static text."
        )
        if warning_msg not in warnings:
            warnings.append(warning_msg)
    if not warnings:
        warnings.append(
            "One or more interactive components were degraded to static text after reaching the revision cap."
        )
    degraded["warnings"] = warnings
    return degraded


def make_review_node(
    reader_model: BaseChatModel | None,
    visual_model: BaseChatModel | None,
    render_worker: Any,
    artifact_root: Path,
    *,
    inspect_tool: InspectImageTool | None = None,
) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]:
    """Build the Stage 5 LangGraph node for dual-critic blind review and routing."""

    async def review_node(
        state: AuthoringState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        book_id = state.get("book_id")
        chapter_key = state.get("chapter_key")
        if not book_id or not chapter_key:
            raise ValueError("AuthoringState requires non-empty 'book_id' and 'chapter_key'")

        store = ArtifactStore(artifact_root, book_id, chapter_key)
        blueprint = _coerce_model(state.get("blueprint"), BookBlueprint)
        chapter_script = _coerce_model(
            state.get("chapter_script"), ChapterScript
        ) or store.load_json("chapter_script.json", ChapterScript)

        interactive_artifacts = _load_interactive_artifacts(state, store, chapter_script)
        section_drafts = _load_section_drafts(state, store, chapter_script)
        research_brief = _coerce_model(
            state.get("research_brief"), ResearchBrief
        ) or store.load_json("research_brief.json", ResearchBrief)

        raw_candidate = state.get("candidate_chapter")
        loaded_candidate = store.load_json("candidate_chapter.json", _JsonDictDoc)
        if isinstance(raw_candidate, dict):
            candidate_chapter = copy.deepcopy(raw_candidate)
        elif loaded_candidate is not None:
            candidate_chapter = loaded_candidate.model_dump(mode="json")
        elif chapter_script is not None and section_drafts:
            candidate_chapter = assemble_candidate_chapter(
                chapter_script,
                section_drafts,
                interactive_artifacts,
                research_brief=research_brief,
            )
            store.save_json(
                "candidate_chapter.json",
                _JsonDictDoc.model_validate(candidate_chapter),
            )
        else:
            raise ValueError("AuthoringState requires 'candidate_chapter' or 'section_drafts'")
        candidate_chapter.pop("assessment", None)
        frozen_env = state.get("frozen_env", "")
        revision_round = int(state.get("revision_round", 0))

        configurable = (config or {}).get("configurable", {})
        on_progress: ProgressCallback | None = (
            configurable.get("on_progress") if isinstance(configurable, dict) else None
        )
        raw_thread_id = (
            configurable.get("thread_id") if isinstance(configurable, dict) else None
        )
        base_thread_id = str(raw_thread_id or f"{book_id}:{chapter_key}")

        known_sections = _known_section_ids(chapter_script, candidate_chapter)
        known_components = _known_component_ids(
            chapter_script, interactive_artifacts, candidate_chapter
        )

        async def _run_simulated_reader() -> tuple[list[ReviewFinding], bool | None]:
            reader_prompt = (
                "Edit this candidate tutorial. Check the core result and concrete examples.\n"
                f"Context:\n{json.dumps(_strip_assessment_answers(candidate_chapter), ensure_ascii=False, indent=2)}"
            )
            spec = StageAgentSpec(
                stage="review",
                actor="ContentEditor",
                system_prompt=_READER_SYSTEM_PROMPT,
                tools=[],
                max_iterations=3,
            )
            agent = build_stage_agent(
                spec,
                chat_model=reader_model,
                checkpointer=InMemorySaver(),
            )
            thread_id = _subthread_id(base_thread_id, f"review:reader:{revision_round}")
            result = await run_stage_agent(
                agent,
                reader_prompt,
                stage="review",
                actor=spec.actor,
                thread_id=thread_id,
                frozen_env=frozen_env,
                on_progress=on_progress,
                max_iterations=spec.max_iterations,
            )
            raw_text = str(result.get("output_text") or "")
            try:
                return _parse_reader_output(raw_text)
            except (ValidationError, ValueError) as exc:
                retry_prompt = (
                    f"Your previous ContentEditor response failed JSON validation:\n{exc}\n\n"
                    'Return ONLY valid JSON with "findings".'
                )
                retry_result = await run_stage_agent(
                    agent,
                    retry_prompt,
                    stage="review",
                    actor=spec.actor,
                    thread_id=thread_id,
                    frozen_env="",
                    on_progress=on_progress,
                    max_iterations=spec.max_iterations,
                )
                return _parse_reader_output(str(retry_result.get("output_text") or ""))

        async def _render_candidate(candidate: dict[str, Any], suffix: str = "") -> RenderResult:
            render_dir = store.base_dir / "renders" / "chapter" / f"round_{revision_round}{suffix}"
            compiled_preview = {
                **compile_candidate_package(
                    candidate,
                    chapter_script=chapter_script,
                    blueprint=blueprint,
                ),
                "chapter_id": f"preview-{chapter_key}",
                "version": 1,
            }
            return await render_worker.render_chapter(compiled_preview, render_dir)

        async def _run_visual_critic() -> list[ReviewFinding]:
            render_res = await _render_candidate(candidate_chapter)
            visual_payload = {
                "screenshots": {
                    "light_png": str(render_res.light_png),
                    "dark_png": str(render_res.dark_png),
                },
                "console_errors": list(render_res.console_errors),
                "page_errors": list(render_res.page_errors),
                "interactive_artifacts": {
                    cid: {
                        "component_id": art.component_id,
                        "kind": art.kind,
                        "verification_passed": art.verification_passed,
                        "issues": list(art.issues),
                    }
                    for cid, art in interactive_artifacts.items()
                },
                "layout_structure": _build_layout_summary(candidate_chapter),
            }
            visual_prompt = (
                "Inspect the chapter render screenshots, runtime errors, interactive status, "
                "and layout structure. Report any visual or layout defects.\n"
                f"Context:\n{json.dumps(visual_payload, ensure_ascii=False, indent=2)}"
            )
            local_render_tool = InspectLocalRenderTool(renders_root=store.base_dir / "renders")
            tools: list[BaseTool] = [local_render_tool]
            if inspect_tool is not None:
                tools.append(inspect_tool)
            spec = StageAgentSpec(
                stage="review",
                actor="VisualLayoutCritic",
                system_prompt=_VISUAL_SYSTEM_PROMPT,
                tools=tools,
                max_iterations=4,
                use_inspect_image=(inspect_tool is not None),
                use_local_render_image=True,
            )
            agent = build_stage_agent(
                spec,
                chat_model=visual_model,
                inspect_tool=inspect_tool,
                local_render_tool=local_render_tool,
                checkpointer=InMemorySaver(),
            )
            thread_id = _subthread_id(base_thread_id, f"review:visual:{revision_round}")
            result = await run_stage_agent(
                agent,
                visual_prompt,
                stage="review",
                actor=spec.actor,
                thread_id=thread_id,
                frozen_env=frozen_env,
                on_progress=on_progress,
                max_iterations=spec.max_iterations,
            )
            raw_text = str(result.get("output_text") or "")
            try:
                findings = _parse_visual_output(raw_text)
            except (ValidationError, ValueError) as exc:
                retry_prompt = (
                    f"Your previous VisualLayoutCritic response failed JSON validation:\n{exc}\n\n"
                    'Return ONLY valid JSON with a "findings" list.'
                )
                retry_result = await run_stage_agent(
                    agent,
                    retry_prompt,
                    stage="review",
                    actor=spec.actor,
                    thread_id=thread_id,
                    frozen_env="",
                    on_progress=on_progress,
                    max_iterations=spec.max_iterations,
                )
                findings = _parse_visual_output(str(retry_result.get("output_text") or ""))

            return _append_deterministic_render_blocker(
                findings,
                render_res=render_res,
                known_component_ids=known_components,
                interactive_artifacts=interactive_artifacts,
                known_section_ids=known_sections,
            )

        (reader_findings, _), visual_findings = await asyncio.gather(
            _run_simulated_reader(),
            _run_visual_critic(),
        )

        findings: list[ReviewFinding] = [*reader_findings, *visual_findings]
        blockers = [f for f in findings if f.severity == "blocker"]

        # Case A: Clean pass
        if not blockers:
            report = ReviewReport(findings=findings, passed=True)
            store.save_json("review_report.json", report)
            return {
                "review_report": report,
                "revision_round": revision_round,
                "pending_repair": None,
                "publication_decision": "publish",
                "candidate_chapter": candidate_chapter,
            }

        report = ReviewReport(findings=findings, passed=False)

        # Case B: Under revision cap -> targeted invalidation and routing
        if revision_round < _MAX_REVISION_ROUNDS:
            blocker_stages = {b.target_stage for b in blockers}
            target_stage: AuthoringTargetStage = next(
                stage for stage in _UPSTREAM_STAGE_PRIORITY if stage in blocker_stages
            )
            stage_blockers = [b for b in blockers if b.target_stage == target_stage]
            repair_both = target_stage == "author" and "interactive" in blocker_stages
            if repair_both:
                stage_blockers.extend(b for b in blockers if b.target_stage == "interactive")

            known_section_set = set(known_sections)
            matched_section_ids: set[str] = set()
            matched_component_ids: set[str] = set()
            invalidate_section_ids: set[str] | None = None
            invalidate_component_ids: set[str] | None = None

            if target_stage == "author":
                matched_section_ids = {
                    b.target_id for b in stage_blockers if b.target_id in known_section_set
                }
                if matched_section_ids:
                    invalidate_section_ids = matched_section_ids
            if target_stage == "interactive" or repair_both:
                matched_component_ids = {
                    b.target_id for b in stage_blockers if b.target_id in known_components
                }
                if matched_component_ids:
                    invalidate_component_ids = matched_component_ids

            store.invalidate_from(
                target_stage,
                section_ids=invalidate_section_ids,
                component_ids=invalidate_component_ids,
            )

            if repair_both and invalidate_section_ids is not None:
                store.invalidate_from("interactive", component_ids=invalidate_component_ids)

            next_round = revision_round + 1
            if on_progress is not None:
                on_progress(
                    "review_round",
                    stage="review",
                    actor="ReviewGate",
                    detail=f"round {next_round} -> {target_stage}",
                    success=False,
                )

            feedback = "\n".join(
                f"[{b.critic}/{b.target_id}] {b.message}" for b in stage_blockers
            )
            pending_repair: dict[str, Any] = {
                "target_stage": target_stage,
                "repair_interactive": repair_both,
                "target_id": stage_blockers[0].target_id if stage_blockers else "",
                "section_ids": sorted(matched_section_ids) if target_stage == "author" else [],
                "component_ids": (
                    sorted(matched_component_ids) if target_stage == "interactive" or repair_both else []
                ),
                "feedback": feedback,
            }
            return {
                "review_report": report,
                "revision_round": next_round,
                "pending_repair": pending_repair,
                "publication_decision": "revise",
                "candidate_chapter": None,
            }

        # Case C: Revision cap reached -> Review Focus #3 (pedagogical priority over degradation)
        if any(b.target_stage != "interactive" for b in blockers):
            store.save_json("review_report.json", report)
            if on_progress is not None:
                on_progress(
                    "publication_halted",
                    stage="review",
                    actor="ReviewGate",
                    detail="Revision cap reached with unresolved tutorial blockers",
                    success=False,
                )
            return {
                "review_report": report,
                "revision_round": revision_round,
                "pending_repair": None,
                "publication_decision": "halt",
                "candidate_chapter": candidate_chapter,
            }

        degraded_candidate = _degrade_failing_widgets(
            candidate_chapter,
            blockers=blockers,
            interactive_artifacts=interactive_artifacts,
            chapter_script=chapter_script,
        )
        fallback_render = await _render_candidate(degraded_candidate, "_static")
        if fallback_render.page_errors:
            report.findings.append(
                ReviewFinding(
                    critic="visual",
                    severity="blocker",
                    target_stage="author",
                    target_id="chapter",
                    message="Static chapter preview failed: " + "; ".join(fallback_render.page_errors),
                )
            )
            store.save_json("review_report.json", report)
            return {
                "review_report": report,
                "revision_round": revision_round,
                "pending_repair": None,
                "publication_decision": "halt",
                "candidate_chapter": degraded_candidate,
            }
        store.save_json("candidate_chapter.json", _JsonDictDoc.model_validate(degraded_candidate))
        store.save_json("review_report.json", report)
        if on_progress is not None:
            on_progress(
                "publication_degraded",
                stage="review",
                actor="ReviewGate",
                detail="Degraded failing interactive components at revision cap",
                success=True,
            )
        return {
            "review_report": report,
            "revision_round": revision_round,
            "pending_repair": None,
            "publication_decision": "degrade_and_publish",
            "candidate_chapter": degraded_candidate,
        }

    return review_node


def route_after_review(state: AuthoringState) -> ReviewRoute | list[ReviewRoute]:
    """Route Stage 5 review outcome to publish, halt, or the targeted repair stage."""
    decision = state.get("publication_decision")
    if decision in {"publish", "degrade_and_publish"}:
        return "publish"
    if decision == "halt":
        return "halt"

    pending_repair = state.get("pending_repair")
    if isinstance(pending_repair, dict):
        target = pending_repair.get("target_stage") or pending_repair.get("stage")
        if target == "author" and pending_repair.get("repair_interactive"):
            return ["author", "interactive"]
        if target in _UPSTREAM_STAGE_PRIORITY:
            return cast(ReviewRoute, target)
    return "halt"
