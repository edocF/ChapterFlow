from pathlib import Path

import pytest
from pydantic import BaseModel

from chapterflow.authoring.artifacts import (
    ArtifactStore,
)
from chapterflow.authoring.models import (
    AuthoringState,
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
    ResearchBrief,
    ResearchFinding,
    ReviewFinding,
    ReviewReport,
    SectionDraft,
    SectionSpec,
)


def _make_sections(count: int) -> list[SectionSpec]:
    return [
        SectionSpec(
            section_id=f"s{i}",
            title=f"Section {i}",
            entry_state=f"entry {i}",
            conflict=f"conflict {i}",
            target_leap=f"leap {i}",
            hook=f"hook {i}",
        )
        for i in range(1, count + 1)
    ]


def _make_interaction(component_id: str, section_id: str, kind: str = "simulator") -> InteractiveSpec:
    return InteractiveSpec(
        component_id=component_id,
        section_id=section_id,
        kind=kind,  # type: ignore[arg-type]
        placement="before_explain",
        title="Loop Stepper",
        prompt_goal="Observe tick order",
        initial_state={"queue": []},
        controls=["step"],
        expected_insight="Single active callback",
        telemetry_fields=["step"],
    )


def test_blueprint_and_research_models_defaults_and_validation() -> None:
    bp = BookBlueprint(
        book_id="b1",
        title="Async Python",
        goal="Master asyncio",
        chapters=[
            BlueprintChapter(
                chapter_key="01",
                title="Event Loop",
                intent="Understand loop",
            )
        ],
    )
    assert bp.chapters[0].chapter_key == "01"
    assert bp.chapters[0].status == "pending"
    assert bp.chapters[0].focus == ""
    assert bp.chapters[0].prerequisites == []

    with pytest.raises(ValueError):
        BlueprintChapter(
            chapter_key="02",
            title="Tasks",
            intent="Schedule coroutines",
            status="unknown",  # type: ignore[arg-type]
        )

    brief = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="Loop runs one callback at a time",
                quote="runs one",
                url="https://docs.python.org/3/",
                applicability="Single thread",
            )
        ],
        analogies=["Single-lane kitchen pass"],
        case_studies=["Async HTTP scraper"],
        misconceptions=["await creates a thread"],
        evidence_gaps=[],
    )
    assert brief.findings[0].track == "primary_docs"


def test_chapter_script_validates_section_bounds_interaction_count_kind_and_section_refs() -> None:
    valid_zero_interactions = ChapterScript(
        chapter_key="01",
        title="Event Loop",
        running_example="HTTP scraper",
        glossary={"coro": "Coroutine object"},
        sections=_make_sections(3),
        interactions=[],
        hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
    )
    assert len(valid_zero_interactions.sections) == 3

    valid_five_sections_two_interactions = ChapterScript(
        chapter_key="01",
        title="Event Loop",
        running_example="HTTP scraper",
        glossary={},
        sections=_make_sections(5),
        interactions=[
            _make_interaction("sim1", "s2", "simulator"),
            _make_interaction("sc1", "s4", "scenario"),
        ],
        hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
    )
    assert len(valid_five_sections_two_interactions.interactions) == 2

    # < 3 sections rejected
    with pytest.raises(ValueError):
        ChapterScript(
            chapter_key="01",
            title="Event Loop",
            running_example="HTTP scraper",
            glossary={},
            sections=_make_sections(2),
            interactions=[_make_interaction("sim1", "s1")],
            hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
        )

    # > 5 sections rejected
    with pytest.raises(ValueError):
        ChapterScript(
            chapter_key="01",
            title="Event Loop",
            running_example="HTTP scraper",
            glossary={},
            sections=_make_sections(6),
            interactions=[],
            hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
        )

    # > 2 interactions rejected
    with pytest.raises(ValueError):
        ChapterScript(
            chapter_key="01",
            title="Event Loop",
            running_example="HTTP scraper",
            glossary={},
            sections=_make_sections(3),
            interactions=[
                _make_interaction("sim1", "s1"),
                _make_interaction("sim2", "s2"),
                _make_interaction("sc1", "s3", "scenario"),
            ],
            hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
        )

    # Invalid interaction kind rejected
    with pytest.raises(ValueError):
        _make_interaction("quiz1", "s1", "quiz")

    # Interaction referencing missing section_id rejected
    with pytest.raises(ValueError):
        ChapterScript(
            chapter_key="01",
            title="Event Loop",
            running_example="HTTP scraper",
            glossary={},
            sections=_make_sections(3),
            interactions=[_make_interaction("sim1", "s99")],
            hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
        )


def test_draft_artifact_review_and_authoring_state_models() -> None:
    artifact = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>ok</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=True,
        issues=[],
    )
    assert artifact.image_urls == []

    finding = ReviewFinding(
        critic="reader",
        severity="blocker",
        target_stage="author",
        target_id="s2",
        message="Skipped explanation",
    )
    report = ReviewReport(findings=[finding], transfer_passed=False)
    assert report.passed is False

    state: AuthoringState = {
        "book_id": "b1",
        "chapter_key": "01",
        "revision_round": 0,
        "review_report": report,
    }
    assert state["book_id"] == "b1"


def test_artifact_store_persists_loads_and_rejects_traversal(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path, "b1", "01")
    assert store.base_dir == (tmp_path / "books" / "b1" / "authoring" / "01").resolve()

    assert store.load_json("sections/s1.json", SectionDraft) is None

    d1 = SectionDraft(
        section_id="s1",
        title="S1",
        markdown="body1",
        summary_for_next="sum1",
        interaction_anchors=[],
    )
    saved_path = store.save_json("sections/s1.json", d1)
    assert saved_path.exists()
    # No leftover temporary files in sections directory
    assert [p.name for p in saved_path.parent.iterdir()] == ["s1.json"]

    loaded = store.load_json("sections/s1.json", SectionDraft)
    assert loaded == d1

    for bad_name in ("../escape.json", "/abs/path.json", "sections/../../escape.json", "", "a\\b.json"):
        with pytest.raises(ValueError):
            store.save_json(bad_name, d1)
        with pytest.raises(ValueError):
            store.load_json(bad_name, SectionDraft)

    with pytest.raises(ValueError):
        ArtifactStore(tmp_path, "../bad", "01")
    with pytest.raises(ValueError):
        ArtifactStore(tmp_path, "b1", "01/../../bad")


class _StubDoc(BaseModel):
    value: str


def test_artifact_store_selective_and_cascading_invalidation(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path, "b1", "01")

    def seed_all() -> None:
        store.save_json("research_brief.json", _StubDoc(value="rb"))
        store.save_json("chapter_script.json", _StubDoc(value="cs"))
        store.save_json(
            "sections/s1.json",
            SectionDraft(section_id="s1", title="S1", markdown="m1", summary_for_next="n1", interaction_anchors=[]),
        )
        store.save_json(
            "sections/s2.json",
            SectionDraft(section_id="s2", title="S2", markdown="m2", summary_for_next="n2", interaction_anchors=["sim1"]),
        )
        store.save_json("assessment_draft.json", _StubDoc(value="ad"))
        store.save_json(
            "interactive/sim1.json",
            InteractiveArtifact(
                component_id="sim1",
                kind="simulator",
                html="<div></div>",
                scenario_dsl=None,
                telemetry_schema={},
                verification_passed=True,
                issues=[],
            ),
        )
        store.save_json(
            "interactive/sc1.json",
            InteractiveArtifact(
                component_id="sc1",
                kind="scenario",
                html=None,
                scenario_dsl={"steps": []},
                telemetry_schema={},
                verification_passed=True,
                issues=[],
            ),
        )
        store.save_json("candidate_chapter.json", _StubDoc(value="cc"))
        store.save_json("review_report.json", _StubDoc(value="rr"))

    # 1. Targeted author section invalidation
    seed_all()
    removed = store.invalidate_from("author", section_ids={"s2"})
    assert set(removed) == {"sections/s2.json", "candidate_chapter.json", "review_report.json"}
    assert store.load_json("sections/s1.json", SectionDraft) is not None
    assert store.load_json("sections/s2.json", SectionDraft) is None
    assert store.load_json("interactive/sim1.json", InteractiveArtifact) is not None
    assert store.load_json("assessment_draft.json", _StubDoc) is not None
    assert store.load_json("chapter_script.json", _StubDoc) is not None
    assert store.load_json("research_brief.json", _StubDoc) is not None

    # 2. Targeted interactive component invalidation
    seed_all()
    removed_int = store.invalidate_from("interactive", component_ids={"sim1"})
    assert set(removed_int) == {"interactive/sim1.json", "candidate_chapter.json", "review_report.json"}
    assert store.load_json("interactive/sc1.json", InteractiveArtifact) is not None
    assert store.load_json("sections/s1.json", SectionDraft) is not None
    assert store.load_json("sections/s2.json", SectionDraft) is not None

    # 3. Full author stage invalidation cascades through interactive and review
    seed_all()
    removed_author_all = store.invalidate_from("author")
    assert set(removed_author_all) == {
        "sections/s1.json",
        "sections/s2.json",
        "assessment_draft.json",
        "interactive/sim1.json",
        "interactive/sc1.json",
        "candidate_chapter.json",
        "review_report.json",
    }
    assert store.load_json("chapter_script.json", _StubDoc) is not None
    assert store.load_json("research_brief.json", _StubDoc) is not None

    # 4. Architect invalidation preserves research_brief
    seed_all()
    removed_arch = store.invalidate_from("architect")
    assert "chapter_script.json" in removed_arch
    assert "research_brief.json" not in removed_arch
    assert store.load_json("research_brief.json", _StubDoc) is not None

    # 5. Review invalidation removes candidate_chapter and review_report
    seed_all()
    removed_rev = store.invalidate_from("review")
    assert set(removed_rev) == {"candidate_chapter.json", "review_report.json"}
    assert store.load_json("candidate_chapter.json", _StubDoc) is None

    # 6. Research invalidation removes everything
    seed_all()
    removed_res = store.invalidate_from("research")
    assert "research_brief.json" in removed_res
    assert store.load_json("research_brief.json", _StubDoc) is None
