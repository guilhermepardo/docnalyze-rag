"""Step 2: the text of each page of a PDF.

pdfium is native code that runs on files users upload, so it runs in a process of its own (this module, as a program):
a PDF that crashes or hangs it fails alone, and calls never overlap, which pdfium does not support.
"""

import json
import re
import resource
import subprocess
import sys
from pathlib import Path

import pypdfium2 as pdfium

from app.deadline import Deadline
from app.errors import Rejected

MAX_SECONDS = 120
MAX_MEMORY_BYTES = 2 * 1024**3


def extract_pages(path: Path, deadline: Deadline) -> list[str]:
    """One text per page, empty for pages without any, such as scanned ones."""
    timeout = deadline.remaining(at_most=MAX_SECONDS)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.extract", str(path)],
            capture_output=True,
            timeout=timeout,
            cwd=Path(__file__).parent.parent,
            # Nothing else from the environment: no secrets next to an untrusted file.
            env={"PYTHONUTF8": "1"},
        )
    except subprocess.TimeoutExpired:
        deadline.remaining()  # Out of time altogether is worth another try; a slow PDF is not.
        raise Rejected("Reading the PDF took too long.") from None

    if result.returncode != 0:
        raise Rejected("The PDF could not be read: it is damaged or protected by a password.")

    return json.loads(result.stdout)


def clean(text: str) -> str:
    # pdfium marks a word hyphenated across two lines with U+FFFE: join it again.
    text = re.sub(r"\ufffe\s*", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    # Postgres refuses NUL, and UTF-8 has no lone surrogates.
    text = text.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)

    return re.sub(r"\n{3,}", "\n\n", text).strip()


def main() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY_BYTES, MAX_MEMORY_BYTES))
    pages = []
    with pdfium.PdfDocument(sys.argv[1]) as document:
        for page in document:
            text_page = page.get_textpage()
            pages.append(clean(text_page.get_text_range()))
            text_page.close()
            page.close()
    json.dump(pages, sys.stdout)


if __name__ == "__main__":
    main()
