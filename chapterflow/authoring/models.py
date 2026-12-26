"""Pydantic v2 contracts and workflow state for multi-agent chapter authoring."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Self, TypedDict

from pydantic import BaseModel, Field, field_validator, model_validator

from chapterflow.authoring.artifacts import _WINDOWS_RESERVED_DEVICES

_CHAPTER_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")


def _replace_value(_old: Any, new: Any) -> Any:
    """Allow parallel authoring branches to idempotently write the latest value."""
    return new


class BlueprintChapter(BaseModel):
    """Single chapter entry in a book's progressive authoring roadmap."""

    chapter_key: str
    title: str
    intent: str
    status: Literal["pending", "in_progress", "published", "halted"] = "pending"
    focus: str = ""
    prerequisites: list[str] = Field(default_factory=list)

    @field_validator("chapter_key")
    @classmethod
    def _validate_chapter_key(cls, value: str) -> str:
        if not _CHAPTER_KEY_RE.fullmatch(value) or value.upper() in _WINDOWS_RESERVED_DEVICES:
            raise ValueError(
                "chapter_key must match ^[a-z0-9][a-z0-9_-]{0,63}$ and not be a reserved device name"
            )
        return value


class BookBlueprint(BaseModel):
    """Top-level course blueprint co-created with the learner in Stage 0."""

    book_id: str
    title: str
    goal: str
    chapters: list[BlueprintChapter]


class ResearchFinding(BaseModel):
    """Single verified evidence item produced by a Stage 1 research track."""

    track: str
    claim: str
    quote: str
    url: str
    applicability: str


class ResearchBrief(BaseModel):
    """Synthesized multi-track research brief for Stage 2 and Stage 3A."""

    chapter_key: str
    findings: list[ResearchFinding]
    analogies: list[str]
    case_studies: list[str]
    misconceptions: list[str]
    evidence_gaps: list[str]


class SectionSpec(BaseModel):
    """Pedagogical contract for a single progressive chapter section."""

    section_id: str
    title: str
    entry_state: str
    conflict: str
    target_leap: str
    hook: str
    key_takeaway_anchors: list[str] = Field(default_factory=list)


class InteractiveSpec(BaseModel):
    """Specification for an embedded Excalidraw diagram, visual animation, or legacy interactive."""

    component_id: str
    section_id: str
    kind: Literal["diagram", "animation", "simulator", "scenario"]
    placement: Literal["before_explain", "after_explain"]
    title: str
    prompt_goal: str
    initial_state: dict[str, Any]
    controls: list[str]
    expected_insight: str
    telemetry_fields: list[str]


class ChapterScript(BaseModel):
    """Stage 2 pedagogical script governing serial authoring and interactions."""

    chapter_key: str
    title: str
    running_example: str
    glossary: dict[str, str]
    sections: list[SectionSpec] = Field(min_length=3, max_length=5)
    interactions: list[InteractiveSpec] = Field(max_length=2)
    hidden_transfer_task: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_interaction_section_refs(self) -> Self:
        if self.interactions:
            known_sections = {section.section_id for section in self.sections}
            missing = [
                interaction.section_id
                for interaction in self.interactions
                if interaction.section_id not in known_sections
            ]
            if missing:
                raise ValueError(
                    f"Interaction section_ids not present in chapter sections: {missing}"
                )
        return self


class SectionDraft(BaseModel):
    """Stage 3A serial output for one chapter section."""

    section_id: str
    title: str
    markdown: str
    summary_for_next: str
    interaction_anchors: list[str]


class InteractiveArtifact(BaseModel):
    """Stage 3B build and verification output for one visual or interactive component."""

    component_id: str
    kind: Literal["diagram", "animation", "simulator", "scenario"]
    html: str | None
    scenario_dsl: dict[str, Any] | None
    animation_spec: dict[str, Any] | None = None
    diagram_json: dict[str, Any] | None = None
    telemetry_schema: dict[str, Any]
    verification_passed: bool
    issues: list[str]
    image_urls: list[str] = Field(default_factory=list)


class ReviewFinding(BaseModel):
    """Targeted issue reported by a blind Stage 5 critic."""

    critic: Literal["reader", "visual"]
    severity: Literal["blocker", "suggestion"]
    target_stage: Literal["research", "architect", "author", "interactive"]
    target_id: str
    message: str


class ReviewReport(BaseModel):
    """Aggregated Stage 5 dual-critic review outcome."""

    findings: list[ReviewFinding]
    transfer_passed: bool | None = None
    passed: bool = False


class AuthoringState(TypedDict, total=False):
    """LangGraph workflow state passed across chapter authoring stages."""

    book_id: str
    chapter_key: str
    frozen_env: str
    editorial_request: str | None
    blueprint: BookBlueprint
    research_brief: ResearchBrief
    chapter_script: ChapterScript
    section_drafts: dict[str, SectionDraft]
    assessment: dict[str, Any]
    interactive_artifacts: dict[str, InteractiveArtifact]
    candidate_chapter: dict[str, Any] | None
    review_report: ReviewReport
    revision_round: int
    pending_repair: Annotated[dict[str, Any] | None, _replace_value]
    publication_decision: Literal["publish", "degrade_and_publish", "halt", "revise"]
    current_stage: Annotated[str, _replace_value]
    published_result: dict[str, Any]
