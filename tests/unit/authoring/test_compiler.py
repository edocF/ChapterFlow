"""Unit tests for deterministic candidate chapter assembly and compilation."""

from __future__ import annotations

from chapterflow.authoring.compiler import (
    assemble_candidate_chapter,
    compile_candidate_package,
)
from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
    ResearchBrief,
    ResearchFinding,
    SectionDraft,
    SectionSpec,
)
from chapterflow.livingbook.chapter_contract import validate_chapter


def _make_script() -> ChapterScript:
    return ChapterScript(
        chapter_key="01",
        title="Event Loop Mechanics",
        running_example="Single-threaded HTTP crawler",
        glossary={"ready_queue": "FIFO queue of runnable callbacks"},
        sections=[
            SectionSpec(
                section_id="s1",
                title="Why Blocking Stalls",
                entry_state="Knows sync requests",
                conflict="Why do sequential HTTP waits waste time?",
                target_leap="Cooperative yielding at I/O waits",
                hook="Where do waiting tasks go?",
                key_takeaway_anchors=["Yield on I/O"],
            ),
            SectionSpec(
                section_id="s2",
                title="Inside the Ready Queue",
                entry_state="Knows I/O yields",
                conflict="How do ready tasks take turns?",
                target_leap="Trace FIFO ready_queue turns",
                hook="What freezes the loop?",
                key_takeaway_anchors=["FIFO ready_queue"],
            ),
            SectionSpec(
                section_id="s3",
                title="Avoiding Starvation",
                entry_state="Understands ready_queue",
                conflict="Why does CPU work block peers?",
                target_leap="Offload CPU work to executors",
                hook="Apply to crawler throttling",
                key_takeaway_anchors=["Keep callbacks short"],
            ),
        ],
        interactions=[
            InteractiveSpec(
                component_id="sim1",
                section_id="s2",
                kind="simulator",
                placement="before_explain",
                title="Ready Queue Stepper",
                prompt_goal="Step through ready_queue turns",
                initial_state={"queue": ["t1", "t2"]},
                controls=["step"],
                expected_insight="One callback runs per turn",
                telemetry_fields=["step"],
            ),
            InteractiveSpec(
                component_id="sc1",
                section_id="s3",
                kind="scenario",
                placement="after_explain",
                title="Crawler Freeze Triage",
                prompt_goal="Diagnose loop stall",
                initial_state={"latency_ms": 900},
                controls=["choose"],
                expected_insight="Move CPU parsing off the loop",
                telemetry_fields=["choice"],
            ),
        ],
        hidden_transfer_task={"scenario": "Bot stalls", "criteria": ["Offload CPU"]},
    )


def test_assemble_candidate_chapter_replaces_placeholders_and_injects_missing() -> None:
    script = _make_script()
    drafts = {
        "s1": SectionDraft(
            section_id="s1",
            title="Why Blocking Stalls",
            markdown="Intro prose for s1.",
            summary_for_next="s1 summary",
            interaction_anchors=[],
        ),
        "s2": SectionDraft(
            section_id="s2",
            title="Inside the Ready Queue",
            markdown="Lead-in.\n\n{{interaction:sim1}}\n\nFollow-up.",
            summary_for_next="s2 summary",
            interaction_anchors=["sim1"],
        ),
        "s3": SectionDraft(
            section_id="s3",
            title="Avoiding Starvation",
            markdown="Prose without placeholder.",
            summary_for_next="s3 summary",
            interaction_anchors=[],
        ),
    }
    artifacts = {
        "sim1": InteractiveArtifact(
            component_id="sim1",
            kind="simulator",
            html="<div>Stepper</div>",
            scenario_dsl=None,
            telemetry_schema={"fields": ["step"]},
            verification_passed=True,
            issues=[],
        ),
        "sc1": InteractiveArtifact(
            component_id="sc1",
            kind="scenario",
            html=None,
            scenario_dsl={
                "steps": [
                    {
                        "id": "st1",
                        "prompt": "Pick fix",
                        "options": [
                            {
                                "id": "opt1",
                                "label": "Offload",
                                "next_state": "done",
                                "feedback": "Correct",
                            }
                        ],
                    }
                ],
                "summary": "Offload CPU work",
            },
            telemetry_schema={"fields": ["choice"]},
            verification_passed=True,
            issues=[],
        ),
    }
    brief = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="Python asyncio event loop docs",
                quote="runs one callback at a time",
                url="https://docs.python.org/3/library/asyncio-eventloop.html",
                applicability="CPython",
            )
        ],
        analogies=[],
        case_studies=[],
        misconceptions=[],
        evidence_gaps=[],
    )
    assessment = {
        "questions": [
            {
                "id": "q1",
                "prompt": "Why does CPU work stall the loop?",
                "choices": [
                    {"id": "a", "label": "It never yields."},
                    {"id": "b", "label": "Too many threads."},
                ],
                "answer": "a",
                "explanation": "Single-threaded loop waits for callback return.",
            }
        ]
    }

    candidate = assemble_candidate_chapter(
        script,
        drafts,
        artifacts,
        assessment=assessment,
        research_brief=brief,
    )

    assert candidate["schema_version"] == "chapter-package-v2"
    assert candidate["chapter_key"] == "01"
    assert candidate["takeaway_checklist"] == [
        "Yield on I/O",
        "FIFO ready_queue",
        "Keep callbacks short",
    ]
    assert len(candidate["sections"]) == 3

    s2_blocks = candidate["sections"][1]["blocks"]
    assert [b["type"] for b in s2_blocks] == ["RichText", "InteractiveSimulator", "RichText"]
    assert s2_blocks[1]["component_id"] == "sim1"
    assert s2_blocks[1]["html"] == "<div>Stepper</div>"
    assert s2_blocks[1]["verification_passed"] is True

    # sc1 had no placeholder in s3 -> injected at end (after_explain)
    s3_blocks = candidate["sections"][2]["blocks"]
    assert [b["type"] for b in s3_blocks] == ["RichText", "InteractiveScenario"]
    assert s3_blocks[1]["component_id"] == "sc1"
    assert s3_blocks[1]["scenario_dsl"]["summary"] == "Offload CPU work"

    blueprint = BookBlueprint(
        book_id="a" * 32,
        title="Async Python",
        goal="Master asyncio",
        chapters=[
            BlueprintChapter(
                chapter_key="01",
                title="Event Loop Mechanics",
                intent="Understand event loop",
                status="in_progress",
            )
        ],
    )
    compiled = compile_candidate_package(
        candidate, chapter_script=script, blueprint=blueprint
    )
    assert validate_chapter({**compiled, "chapter_id": "ch-01", "version": 1}) == []
    assert len(compiled["sources"]) == 1


def test_assemble_and_compile_remotion_animation_artifact() -> None:
    from chapterflow.authoring.stages.interactive import _interactive_system_prompt

    prompt = _interactive_system_prompt()
    assert "remotion-best-practices" in prompt
    assert "remotion-video-director" in prompt

    script = _make_script()
    script.interactions = [
        InteractiveSpec(
            component_id="anim1",
            section_id="s2",
            kind="animation",
            placement="before_explain",
            title="Event Loop Tick Animation",
            prompt_goal="Animate FIFO ready queue turns",
            initial_state={},
            controls=["play"],
            expected_insight="Callbacks execute sequentially",
            telemetry_fields=["action"],
        )
    ]
    drafts = {
        "s1": SectionDraft(
            section_id="s1",
            title="S1",
            markdown="Intro",
            summary_for_next="next",
            interaction_anchors=[],
        ),
        "s2": SectionDraft(
            section_id="s2",
            title="S2",
            markdown="Before.\n\n{{interaction:anim1}}\n\nAfter.",
            summary_for_next="next",
            interaction_anchors=["anim1"],
        ),
        "s3": SectionDraft(
            section_id="s3",
            title="S3",
            markdown="Wrap up",
            summary_for_next="done",
            interaction_anchors=[],
        ),
    }
    artifacts = {
        "anim1": InteractiveArtifact(
            component_id="anim1",
            kind="animation",
            html=None,
            scenario_dsl=None,
            animation_spec={
                "fps": 30,
                "width": 960,
                "height": 540,
                "style": "terminal",
                "scenes": [
                    {
                        "id": "sc_1",
                        "title": "1. Queue Tick",
                        "duration_frames": 90,
                        "transition": "fade",
                        "caption": "One callback runs per turn.",
                        "elements": [
                            {
                                "id": "h1",
                                "kind": "heading",
                                "content": "FIFO Ready Queue",
                                "enter_frame": 0,
                                "motion": "slide_up",
                                "tone": "accent",
                            }
                        ],
                    }
                ],
            },
            telemetry_schema={"fields": ["action"]},
            verification_passed=True,
            issues=[],
        )
    }

    candidate = assemble_candidate_chapter(script, drafts, artifacts)
    s2_blocks = candidate["sections"][1]["blocks"]
    assert [b["type"] for b in s2_blocks] == ["RichText", "InteractiveAnimation", "RichText"]

    compiled = compile_candidate_package(candidate, chapter_script=script)
    assert validate_chapter({**compiled, "chapter_id": "ch-01", "version": 1}) == []
    anim_elements = [
        el
        for el in compiled["render_spec"]["elements"].values()
        if el["type"] == "RemotionAnimation"
    ]
    assert len(anim_elements) == 1
    assert anim_elements[0]["props"]["style"] == "terminal"
    assert len(anim_elements[0]["props"]["scenes"]) == 1
