from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def test_it_is_healthy_when_the_database_answers(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_it_starts_without_the_database_and_reports_it(settings: Settings) -> None:
    # Nothing listens on port 1.
    with TestClient(create_app(settings.model_copy(update={"db_port": 1}))) as client:
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"detail": "The database is unavailable."}


def test_it_publishes_no_documentation(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        assert [client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 404]
