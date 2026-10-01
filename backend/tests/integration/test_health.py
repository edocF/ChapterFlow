from fastapi.testclient import TestClient

from chapterflow.config import Settings
from chapterflow.main import create_app


def test_health_reports_process_liveness_without_database_access() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://invalid:invalid@127.0.0.1:1/unreachable",
        checkpoint_database_url="postgresql://invalid:invalid@127.0.0.1:1/unreachable",
        app_env="test",
        _env_file=None,
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "chapterflow-backend",
        "environment": "test",
    }
