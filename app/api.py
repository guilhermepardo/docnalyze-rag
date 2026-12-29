"""The calls to docnalyze-api, with the token both services share."""

from typing import Literal
from uuid import UUID

import httpx2 as httpx

from app.config import Settings
from app.errors import Postponed

# no_text: nothing to index, such as a scanned PDF.
Status = Literal["indexed", "no_text", "failed"]

TIMEOUT_SECONDS = 15


def download_url(client: httpx.Client, settings: Settings, file_id: UUID) -> str | None:
    """A link to the PDF that lasts five minutes. None when the file was deleted."""
    response = _call(client, settings, "GET", f"/rag/files/{file_id}/download-url")
    if response.status_code == 410:
        return None
    try:
        return _successful(response).json()["url"]
    except ValueError, KeyError, TypeError:
        raise Postponed("docnalyze-api returned an unexpected reply.") from None


def report(client: httpx.Client, settings: Settings, file_id: UUID, status: Status, error: str | None) -> None:
    _successful(
        _call(client, settings, "POST", f"/rag/files/{file_id}/ingestion", json={"status": status, "error": error})
    )


def _call(client: httpx.Client, settings: Settings, method: str, path: str, **options) -> httpx.Response:
    try:
        return client.request(
            method,
            settings.api_url.rstrip("/") + path,
            headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}", "Accept": "application/json"},
            timeout=TIMEOUT_SECONDS,
            **options,
        )
    except httpx.HTTPError as error:
        raise Postponed(f"docnalyze-api could not be reached ({type(error).__name__}).") from None


def _successful(response: httpx.Response) -> httpx.Response:
    if not response.is_success:
        raise Postponed(f"docnalyze-api refused the request (HTTP {response.status_code}).")

    return response
