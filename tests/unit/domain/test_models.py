import pytest
from pydantic import ValidationError

from chapterflow.domain.enums import ContentStatus, MasteryStatus
from chapterflow.domain.evidence import (
    Evidence,
    EvidenceKind,
    EvidenceSource,
    EvidenceSourceKind,
)
from chapterflow.domain.learner_states import CompetencyState, LearnerState
from chapterflow.domain.planning import (
    PlanningError,
    PlanningResult,
    PlanningStatus,
)
from chapterflow.domain.roadmaps import Roadmap, RoadmapNode


def test_learner_state_keeps_readable_summary_and_structured_competencies() -> None:
    state = LearnerState(
        version=1,
        summary_markdown="用户理解协程，但还不能解释事件循环的调度过程。",
        competencies=(
            CompetencyState(
                competency_id="event-loop",
                name="解释事件循环",
                mastery_status=MasteryStatus.DEVELOPING,
                confidence=0.55,
                evidence_ids=("evidence-01",),
            ),
        ),
    )

    assert state.summary_markdown.startswith("用户理解协程")
    assert state.competencies[0].mastery_status is MasteryStatus.DEVELOPING


def test_confidence_must_stay_between_zero_and_one() -> None:
    with pytest.raises(ValidationError):
        Evidence(
            evidence_id="evidence-01",
            kind=EvidenceKind.CONVERSATION_RESPONSE,
            summary="用户描述了自己的异步编程经验。",
            sources=(
                EvidenceSource(
                    kind=EvidenceSourceKind.USER_MESSAGE,
                    source_id="msg-01",
                ),
            ),
            confidence=1.1,
        )


def test_evidence_sources_identify_the_original_input_kind() -> None:
    evidence = Evidence(
        evidence_id="evidence-01",
        kind=EvidenceKind.CHAPTER_INTERACTION,
        summary="用户正确解释了事件循环的调度顺序。",
        sources=(
            EvidenceSource(
                kind=EvidenceSourceKind.USER_MESSAGE,
                source_id="msg-user-01",
            ),
            EvidenceSource(
                kind=EvidenceSourceKind.LEARNING_EVENT,
                source_id="event-01",
            ),
        ),
        confidence=0.8,
    )

    assert [(source.kind, source.source_id) for source in evidence.sources] == [
        (EvidenceSourceKind.USER_MESSAGE, "msg-user-01"),
        (EvidenceSourceKind.LEARNING_EVENT, "event-01"),
    ]


def test_roadmap_node_targets_competencies_without_copying_learner_state() -> None:
    node = roadmap_node(
        "node-01",
        "事件循环如何调度协程",
        target_competency_ids=("event-loop", "coroutine-scheduling"),
    )

    assert node.target_competency_ids == ("event-loop", "coroutine-scheduling")
    assert "mastery_status" not in type(node).model_fields
    assert "evidence_ids" not in type(node).model_fields

    with pytest.raises(ValidationError):
        RoadmapNode(
            node_id="node-02",
            topic="错误的重复状态",
            expected_capability="能够解释为什么路线图不保存掌握状态",
            target_competency_ids=("event-loop",),
            mastery_status=MasteryStatus.DEVELOPING,
        )


def test_roadmap_requires_unique_non_empty_topics_and_node_ids() -> None:
    first = roadmap_node("node-01", "理解事件循环")

    with pytest.raises(ValidationError, match="topic"):
        Roadmap(
            version=1,
            learning_goal="掌握 Python 异步编程",
            nodes=(first, roadmap_node("node-02", "  理解事件循环  ")),
        )

    with pytest.raises(ValidationError, match="node_id"):
        Roadmap(
            version=1,
            learning_goal="掌握 Python 异步编程",
            nodes=(first, roadmap_node("node-01", "使用异步任务")),
        )

    with pytest.raises(ValidationError):
        roadmap_node("node-02", "   ")


def test_roadmap_rejects_unknown_or_self_prerequisites() -> None:
    with pytest.raises(ValidationError, match="prerequisite"):
        Roadmap(
            version=1,
            learning_goal="掌握 Python 异步编程",
            nodes=(
                roadmap_node(
                    "node-01",
                    "理解事件循环",
                    prerequisite_node_ids=("missing-node",),
                ),
            ),
        )

    with pytest.raises(ValidationError, match="prerequisite"):
        Roadmap(
            version=1,
            learning_goal="掌握 Python 异步编程",
            nodes=(
                roadmap_node(
                    "node-01",
                    "理解事件循环",
                    prerequisite_node_ids=("node-01",),
                ),
            ),
        )


def test_planning_result_ready_requires_persisted_ids_and_topic() -> None:
    result = PlanningResult(
        status=PlanningStatus.READY,
        learner_state_id="learner-state-01",
        roadmap_version_id="roadmap-01",
        next_chapter_topic="事件循环如何调度协程",
    )

    assert result.next_chapter_topic == "事件循环如何调度协程"

    with pytest.raises(ValidationError, match="next_chapter_topic"):
        PlanningResult(
            status=PlanningStatus.READY,
            learner_state_id="learner-state-01",
            roadmap_version_id="roadmap-01",
        )


def test_planning_result_complete_and_failed_have_distinct_shapes() -> None:
    complete = PlanningResult(
        status=PlanningStatus.COMPLETE,
        learner_state_id="learner-state-03",
        roadmap_version_id="roadmap-03",
    )
    failed = PlanningResult(
        status=PlanningStatus.FAILED,
        error=PlanningError(code="planning_model_error", message="规划模型暂时不可用"),
    )

    assert complete.next_chapter_topic is None
    assert failed.error is not None

    with pytest.raises(ValidationError, match="error"):
        PlanningResult(status=PlanningStatus.FAILED)

    with pytest.raises(ValidationError, match="next_chapter_topic"):
        PlanningResult(
            status=PlanningStatus.COMPLETE,
            learner_state_id="learner-state-03",
            roadmap_version_id="roadmap-03",
            next_chapter_topic="不应继续写章",
        )


def roadmap_node(
    node_id: str,
    topic: str,
    *,
    prerequisite_node_ids: tuple[str, ...] = (),
    target_competency_ids: tuple[str, ...] = ("event-loop",),
) -> RoadmapNode:
    return RoadmapNode(
        node_id=node_id,
        topic=topic,
        expected_capability=f"能够{topic}",
        target_competency_ids=target_competency_ids,
        prerequisite_node_ids=prerequisite_node_ids,
        content_status=ContentStatus.PENDING,
    )
