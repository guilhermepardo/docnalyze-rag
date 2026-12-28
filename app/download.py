"""Step 1: download the PDF from Cloudinary, through the short-lived link docnalyze-api sends."""

from pathlib import Path
from urllib.parse import urlsplit

import httpx2 as httpx

from app.deadline import Deadline
from app.errors import Rejected, Unavailable

ALLOWED_HOST = "api.cloudinary.com"
# docnalyze-api's upload limit (CloudinaryService::MAX_FILE_BYTES).
MAX_BYTES = 20 * 1024 * 1024


def download(client: httpx.Client, url: str, path: Path, deadline: Deadline) -> None:
    # Only Cloudinary, and no redirects, so a wrong link can never make this service fetch an internal address.
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != ALLOWED_HOST:
        raise Rejected("The download link is not a Cloudinary address.")

    size = 0
    try:
        with (
            client.stream("GET", url, timeout=deadline.remaining(at_most=30), follow_redirects=False) as response,
            path.open("wb") as file,
        ):
            if response.status_code != 200:
                raise Unavailable(f"Cloudinary did not return the file (HTTP {response.status_code}).")
            for data in response.iter_bytes():
                deadline.remaining()
                size += len(data)
                if size > MAX_BYTES:
                    raise Rejected("The file is too large.")
                file.write(data)
    except httpx.HTTPError as error:
        # The error's own message can contain the signed link.
        raise Unavailable(f"The file could not be downloaded ({type(error).__name__}).") from None
