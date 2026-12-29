"""The whole pipeline, with Cloudinary and Cloudflare faked."""

import json
from collections.abc import Iterator
from uuid import uuid4

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from psycopg import Connection

from app import download, embed, extract, main
from app.config import Settings
from app.deadline import Deadline
from app.extract import Block, extract_blocks
from app.main import create_app
from tests.pdfs import lease

URL = "https://api.cloudinary.com/v1_1/cloud/image/download?signature=secret"


class Services:
    """Cloudinary and Workers AI."""

    def __init__(self) -> None:
        self.file = httpx.Response(200, content=b"%PDF-1.7 faked")
        self.workers_ai: httpx.Response | None = None  # None: one vector per text.
        self.batches: list[int] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "api.cloudinary.com":
            return self.file
        if self.workers_ai:
            return self.workers_ai
        texts = json.loads(request.content)["text"]
        self.batches.append(len(texts))
        return httpx.Response(200, json={"result": {"data": [[0.5] * 1024 for _ in texts]}, "success": True})


@pytest.fixture
def services() -> Services:
    return Services()


@pytest.fixture
def blocks(monkeypatch: pytest.MonkeyPatch) -> list[Block]:
    """What Docling reads, faked because it takes seconds: only the tests that say so run it."""
    blocks = [Block("text", "Some text.", 1, 1)]
    monkeypatch.setattr(main, "extract_blocks", lambda path, deadline: blocks)

    return blocks


@pytest.fixture
def api(settings: Settings, services: Services, connection: Connection, blocks: list[Block]) -> Iterator[TestClient]:
    app = create_app(settings, httpx.Client(transport=httpx.MockTransport(services)))
    with TestClient(app, headers={"Authorization": "Bearer " + "t" * 32}) as client:
        yield client


def ingest(api: TestClient, **overrides):
    return api.post("/ingest", json={"file_id": str(uuid4()), "version": 1, "url": URL, **overrides})


def test_a_file_becomes_chunks_with_vectors(
    api: TestClient, services: Services, connection: Connection, blocks: list[Block]
) -> None:
    blocks[:] = [Block("heading", "Rent", 1, 1, 1), Block("text", "Paid monthly.", 1, 2)]
    file_id = uuid4()

    response = ingest(api, file_id=str(file_id), version=7)

    assert (response.status_code, response.json()) == (200, {"status": "indexed", "chunks": 1})
    rows = connection.execute(
        "SELECT file_id, position, version, start_page, end_page, headings, text, vector_dims(embedding) FROM chunks"
    ).fetchall()
    assert rows == [(file_id, 0, 7, 1, 2, "Rent", "Paid monthly.", 1024)]
    assert json.loads(services.requests[1].content) == {"text": ["Rent\n\nPaid monthly."]}
    assert services.requests[1].headers["Authorization"] == "Bearer key"
    assert services.requests[1].url.path == "/client/v4/accounts/account/ai/run/@cf/baai/bge-m3"


def test_the_whole_pipeline_with_docling(
    api: TestClient, services: Services, connection: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "extract_blocks", extract_blocks)
    services.file = httpx.Response(200, content=lease())

    assert ingest(api).json()["status"] == "indexed"
    headings = connection.execute("SELECT headings FROM chunks WHERE text LIKE '%| Month |%'").fetchall()
    assert headings == [("2 Payments",)]


def test_long_documents_are_embedded_in_batches(api: TestClient, services: Services, blocks: list[Block]) -> None:
    blocks[:] = [Block("text", "x" * 1000, 1, 1)] * 250

    assert ingest(api).json()["chunks"] == 250
    assert sum(services.batches) == 250
    assert max(services.batches) <= embed.BATCH_SIZE


def test_a_batch_is_limited_in_characters_and_vectors_keep_their_order(settings: Settings) -> None:
    sizes = []

    def workers_ai(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["text"]
        sizes.append(sum(map(len, texts)))
        return httpx.Response(200, json={"result": {"data": [[float(text)] * 1024 for text in texts]}})

    texts = [str(number).zfill(1600) for number in range(200)]
    with httpx.Client(transport=httpx.MockTransport(workers_ai)) as client:
        vectors = embed.embed(client, settings, texts, Deadline(30))

    assert max(sizes) <= embed.BATCH_CHARS
    assert vectors[:, 0].tolist() == list(range(200))


def test_a_pdf_without_text_has_nothing_to_index_and_drops_older_chunks(
    api: TestClient, services: Services, connection: Connection, blocks: list[Block]
) -> None:
    file_id = str(uuid4())
    ingest(api, file_id=file_id)
    blocks.clear()

    response = ingest(api, file_id=file_id, version=2)

    assert response.json() == {"status": "no_text", "chunks": 0}
    assert connection.execute("SELECT count(*) FROM chunks").fetchone() == (0,)
    assert len(services.batches) == 1


def test_an_older_version_is_a_conflict(api: TestClient) -> None:
    file_id = str(uuid4())
    ingest(api, file_id=file_id, version=2)

    assert ingest(api, file_id=file_id, version=1).status_code == 409


@pytest.mark.parametrize(
    "url",
    [
        "http://api.cloudinary.com/file",
        "https://127.0.0.1/file",
        "https://api.cloudinary.com.evil.test/file",
        "https://api.cloudinary.com@evil.test/file",
        "https://api.cloudinary.com:8080/file",
        "file:///etc/passwd",
    ],
)
def test_only_cloudinary_links_are_downloaded(api: TestClient, services: Services, url: str) -> None:
    assert ingest(api, url=url).status_code == 422
    assert services.requests == []


def test_redirects_are_not_followed(api: TestClient, services: Services) -> None:
    services.file = httpx.Response(302, headers={"Location": "http://127.0.0.1/"})

    assert ingest(api).status_code == 503
    assert len(services.requests) == 1


def test_files_over_the_limit_are_rejected(
    api: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(download, "MAX_BYTES", 10)

    assert ingest(api).json() == {"message": "The file is too large."}


def test_a_used_up_quota_waits_for_its_reset(api: TestClient, services: Services, connection: Connection) -> None:
    services.workers_ai = httpx.Response(429, json={"errors": [{"code": 3036, "message": "used up"}]})

    response = ingest(api)

    assert response.status_code == 503
    assert 0 < int(response.headers["Retry-After"]) <= 24 * 3600 + 60
    assert connection.execute("SELECT count(*) FROM chunks").fetchone() == (0,)


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        (httpx.Response(429, json={"errors": [{"code": 3040, "message": "busy"}]}), 503),
        (httpx.Response(401, json={"errors": [{"code": 10000, "message": "token"}]}), 503),
        (httpx.Response(500, text="oops"), 503),
        (httpx.Response(200, json={"result": {"data": []}}), 503),
        (httpx.Response(200, json={"result": {"data": [[0.5]]}}), 503),
        (httpx.Response(200, json={"result": {"data": [[None] * 1024]}}), 503),
        (httpx.Response(400, json={"errors": [{"code": 3003, "message": "bad"}]}), 422),
    ],
)
def test_other_workers_ai_failures(api: TestClient, services: Services, reply: httpx.Response, status: int) -> None:
    services.workers_ai = reply

    response = ingest(api)

    assert response.status_code == status
    assert "Retry-After" not in response.headers


def test_deleting_a_file_deletes_its_chunks(api: TestClient, connection: Connection) -> None:
    file_id = str(uuid4())
    ingest(api, file_id=file_id)

    assert api.delete(f"/files/{file_id}").status_code == 204
    assert api.delete(f"/files/{file_id}").status_code == 204
    assert connection.execute("SELECT count(*) FROM chunks").fetchone() == (0,)


@pytest.mark.parametrize("authorization", ["", "Bearer wrong", "Bearer é", "Basic " + "t" * 32])
def test_the_token_is_required(api: TestClient, authorization: str) -> None:
    headers = {"Authorization": authorization.encode()}

    assert api.post("/ingest", headers=headers, json={}).status_code == 401
    assert api.delete(f"/files/{uuid4()}", headers=headers).status_code == 401


def test_health_needs_no_token_and_docs_are_not_published(api: TestClient) -> None:
    api.headers.pop("Authorization")

    assert api.get("/health").json() == {"status": "ok"}
    assert [api.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 404]


def test_a_file_that_waits_for_another_is_not_downloaded_and_tried_again_soon(
    api: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extract, "MAX_WAIT_SECONDS", 0.01)

    with extract.turn_to_read():
        response = ingest(api)

    assert (response.status_code, response.headers["Retry-After"]) == (503, "30")
    assert services.requests == []
    assert ingest(api).status_code == 200


def test_failures_are_logged_with_the_file(
    api: TestClient, services: Services, caplog: pytest.LogCaptureFixture
) -> None:
    services.file = httpx.Response(500)
    file_id = str(uuid4())

    ingest(api, file_id=file_id)

    assert file_id in caplog.text
