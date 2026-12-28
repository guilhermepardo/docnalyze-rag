"""Steps 3 and 4: one vector per text, from Cloudflare Workers AI. The text leaves this server."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx2 as httpx
import numpy as np

from app.config import Settings
from app.deadline import Deadline
from app.errors import Rejected, Unavailable

# Changing the model means indexing every file again.
MODEL = "@cf/baai/bge-m3"
DIMENSIONS = 1024
BATCH_SIZE = 100
# Keeps a request under the model's 60,000 tokens even if every character is a token.
BATCH_CHARS = 50_000
# A long PDF has thousands of sentences: one request at a time could take longer than the deadline.
PARALLEL_REQUESTS = 4
QUOTA_EXHAUSTED_CODE = 3036


def embed(client: httpx.Client, settings: Settings, texts: list[str], deadline: Deadline) -> np.ndarray:
    """One row per text."""
    if not texts:
        return np.empty((0, DIMENSIONS), dtype=np.float32)

    with ThreadPoolExecutor(PARALLEL_REQUESTS) as executor:
        # After a failure, the requests that have not started are cancelled.
        return np.concatenate(
            list(executor.map(lambda batch: _embed_batch(client, settings, batch, deadline), _batches(texts)))
        )


def _batches(texts: list[str]) -> list[list[str]]:
    batches = [[]]
    chars = 0
    for text in texts:
        if batches[-1] and (len(batches[-1]) == BATCH_SIZE or chars + len(text) > BATCH_CHARS):
            batches.append([])
            chars = 0
        batches[-1].append(text)
        chars += len(text)

    return batches


def _embed_batch(client: httpx.Client, settings: Settings, texts: list[str], deadline: Deadline) -> np.ndarray:
    try:
        response = client.post(
            f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/run/{MODEL}",
            headers={"Authorization": f"Bearer {settings.cloudflare_workers_ai_api_key.get_secret_value()}"},
            json={"text": texts},
            timeout=deadline.remaining(at_most=60),
        )
    except httpx.HTTPError as error:
        raise Unavailable(f"Workers AI could not be reached ({type(error).__name__}).") from None

    if response.status_code != 200:
        raise _error(response)

    try:
        vectors = np.array(response.json()["result"]["data"], dtype=np.float32)
        valid = vectors.shape == (len(texts), DIMENSIONS) and np.isfinite(vectors).all()
    except ValueError, KeyError, TypeError:
        valid = False
    if not valid:
        raise Unavailable("Workers AI returned an unexpected reply.")

    return vectors


def _error(response: httpx.Response) -> Exception:
    try:
        codes = [error["code"] for error in response.json()["errors"]]
    except ValueError, KeyError, TypeError:
        codes = []

    if QUOTA_EXHAUSTED_CODE in codes:
        return Unavailable("The daily Workers AI allocation is used up.", retry_after=_seconds_until_quota_reset())

    message = f"Workers AI refused the request (HTTP {response.status_code}, codes {codes})."
    # Any other refusal, such as a wrong token, is about this service and not about the file.
    return Rejected(message) if response.status_code in (400, 413) else Unavailable(message)


def _seconds_until_quota_reset() -> int:
    """The allocation resets at 00:00 UTC. A minute later, in case the clocks differ."""
    now = datetime.now(UTC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

    return int((midnight - now).total_seconds()) + 60
