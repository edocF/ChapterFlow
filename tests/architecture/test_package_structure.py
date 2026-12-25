import ast
from importlib.util import find_spec
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import inspect

from chapterflow.api.schemas.learning_tasks import LearningTaskResponse, StartLearningTaskRequest
from chapterflow.db.base import Base
from chapterflow.db.models import LearningTask
from chapterflow.domain.evidence import Evidence
from chapterflow.domain.learner_states import LearnerState
from chapterflow.domain.roadmaps import Roadmap

PROJECT_DIR = Path(__file__).parents[2]
SOURCE_DIR = PROJECT_DIR / "chapterflow"
LEGACY_MODULES = {
    "chapterflow.cli",
    "chapterflow.contracts",
    "chapterflow.learning_model",
    "chapterflow.persistence",
    "chapterflow.tools",
    "chapterflow.gateway",
}


def test_models_belong_to_their_http_domain_and_database_layers() -> None:
    for schema in (StartLearningTaskRequest, LearningTaskResponse):
        assert schema.__module__.startswith("chapterflow.api.schemas.")
        assert issubclass(schema, BaseModel)
        assert not issubclass(schema, Base)
    for model in (Evidence, LearnerState, Roadmap):
        assert model.__module__.startswith("chapterflow.domain.")
        assert issubclass(model, BaseModel)
        assert not issubclass(model, Base)
    assert LearningTask.__module__.startswith("chapterflow.db.models.")
    assert inspect(LearningTask).local_table is Base.metadata.tables["chapterflow.learning_tasks"]
    assert not issubclass(LearningTask, BaseModel)


def test_legacy_packages_are_no_longer_importable() -> None:
    remaining = [name for name in sorted(LEGACY_MODULES) if find_spec(name) is not None]
    assert remaining == [], f"Legacy packages still exist: {remaining}"


def test_client_imports_do_not_depend_on_legacy_packages() -> None:
    violations = []
    for path in [*SOURCE_DIR.rglob("*.py"), *(PROJECT_DIR / "migrations").rglob("*.py")]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
                if node.module == "chapterflow":
                    modules.extend(f"chapterflow.{alias.name}" for alias in node.names)
            for module in modules:
                if any(module == old or module.startswith(f"{old}.") for old in LEGACY_MODULES):
                    violations.append(f"{path.relative_to(PROJECT_DIR)}:{node.lineno}: {module}")
    assert violations == [], "Legacy imports remain:\n" + "\n".join(violations)
