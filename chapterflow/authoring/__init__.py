"""Multi-agent closed-loop book authoring package."""

from chapterflow.authoring.artifacts import (
    ArtifactStore,
    AuthoringStage,
)
from chapterflow.authoring.course_lead import (
    CourseLeadAgent,
    detect_structural_blueprint_change,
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
from chapterflow.authoring.workflow import AuthoringOutcome, AuthoringWorkflow

__all__ = [
    "ArtifactStore",
    "AuthoringOutcome",
    "AuthoringStage",
    "AuthoringState",
    "AuthoringWorkflow",
    "BlueprintChapter",
    "BookBlueprint",
    "ChapterScript",
    "CourseLeadAgent",
    "InteractiveArtifact",
    "InteractiveSpec",
    "ResearchBrief",
    "ResearchFinding",
    "ReviewFinding",
    "ReviewReport",
    "SectionDraft",
    "SectionSpec",
    "detect_structural_blueprint_change",
]
