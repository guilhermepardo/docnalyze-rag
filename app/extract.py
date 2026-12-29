"""Step 2: the structure of a PDF (headings, paragraphs and tables, in reading order), with Docling.

Docling and its models are heavy, and run native code on files users upload. So it runs in a process of its own (this
module, as a program): a PDF that crashes or hangs it fails alone, and its memory is given back at the end.
"""

import json
import logging
import re
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from app.deadline import Deadline
from app.errors import Rejected, Unavailable

logger = logging.getLogger("uvicorn.error")

ROOT = Path(__file__).parent.parent
# Downloaded beforehand (see the README), never while the service runs.
MODELS = ROOT / "models"

# Leaves time in INGEST_DEADLINE_SECONDS to wait, download the file and embed its chunks.
MAX_SECONDS = 420
# How the program ends when the file is at fault. Any other error is about this service, such as missing models.
UNREADABLE = 2

# A longer "heading" is a paragraph that Docling took for one.
MAX_HEADING_CHARS = 200

CHECKBOXES = {"checkbox_selected": "[x]", "checkbox_unselected": "[ ]"}

CHINESE_JAPANESE = "\u3001-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff01-\uff60"

# One PDF at a time: Docling already uses every core, and about 2 GB of memory.
_one_at_a_time = Lock()
# Most PDFs take less than this. After it, the file goes back to docnalyze-api's queue instead of using up its time.
MAX_WAIT_SECONDS = 20
RETRY_AFTER_SECONDS = 30


@dataclass(frozen=True)
class Block:
    """A heading, a paragraph, a list item, or a whole table in Markdown."""

    kind: Literal["heading", "text", "list_item", "table"]
    text: str
    start_page: int
    end_page: int
    # Of a heading: 1 is the highest.
    level: int = 0


@contextmanager
def turn_to_read() -> Iterator[None]:
    """Hold this while downloading and reading a PDF. A `retry_after` is not counted as an error by docnalyze-api."""
    if not _one_at_a_time.acquire(timeout=MAX_WAIT_SECONDS):
        raise Unavailable("Another PDF is being read.", retry_after=RETRY_AFTER_SECONDS)
    try:
        yield
    finally:
        _one_at_a_time.release()


def extract_blocks(path: Path, deadline: Deadline) -> list[Block]:
    """Nothing for a PDF without text, such as a scanned one. Repeated page headers and footers are left out."""
    result = _run(path, deadline)
    if result.returncode != 0:
        # Only for this service's log: it is too detailed for docnalyze-api.
        logger.warning("Docling ended with %d: %s", result.returncode, result.stderr.decode(errors="replace")[-2000:])
    if result.returncode == UNREADABLE:
        raise Rejected("The PDF could not be read: it is damaged or protected by a password.")
    if result.returncode == -signal.SIGKILL:  # What Linux does when memory runs out.
        raise Unavailable("Docling was stopped, probably because memory ran out.")
    if result.returncode < 0:
        raise Rejected("The PDF could not be read: it is damaged or too complex.")
    if result.returncode != 0:
        raise Unavailable("Docling failed. The reason is in docnalyze-rag's log.")

    reply = json.loads(result.stdout)
    if pages := reply["failed_pages"]:
        # Better no file than one with gaps that nobody knows about.
        listed = ", ".join(map(str, pages[:10])) + (", ..." if len(pages) > 10 else "")
        raise Rejected(f"Some pages of the PDF could not be read: {listed}.")

    return [Block(**block) for block in reply["blocks"]]


def _run(path: Path, deadline: Deadline) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [sys.executable, "-m", "app.extract", str(path), str(MODELS)],
            capture_output=True,
            timeout=deadline.remaining(at_most=MAX_SECONDS),
            cwd=ROOT,
            # Nothing else from the environment: no secrets next to an untrusted file.
            env={"PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "HOME": str(path.parent)},
        )
    except subprocess.TimeoutExpired:
        deadline.remaining()  # Out of time altogether is worth another try; a slow PDF is not.
        raise Rejected("Reading the PDF took too long.") from None


def clean(text: str) -> str:
    # Postgres refuses NUL, and UTF-8 has no lone surrogates.
    text = text.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")
    # Invisible characters inside words, which searches for exact words would not match. A soft hyphen can also have the
    # end of its line after it.
    text = re.sub("\u00ad\\s*|[\u200b\u2060\ufeff]", "", text)
    # Lines drawn with characters, such as "-----" between sections or "_____" to sign on.
    text = re.sub(r"([-_=*~─━═—])\1{4,}", " ", text)
    text = re.sub(r"[^\S\n]+", " ", text)
    # The dots of a table of contents.
    text = re.sub(r"(?:\. ?){5,}", "… ", text)
    # Chinese and Japanese have no spaces: these come from the ends of the lines.
    text = re.sub(rf"(?<=[{CHINESE_JAPANESE}]) (?=[{CHINESE_JAPANESE}])", "", text)
    text = re.sub(r" ?\n ?", "\n", text)

    return re.sub(r"\n{3,}", "\n\n", text).strip()


def table_markdown(rows: list[list[str]], header_rows: int, caption: str = "") -> str:
    """The caption, then the table. Markdown has a single header row, so several are merged into one."""
    rows = [[clean(cell).replace("\n", " ").replace("|", "\\|") for cell in row] for row in rows]
    if not any(cell for row in rows for cell in row):
        return clean(caption)

    header_rows = max(header_rows, 1)
    header = [" ".join(dict.fromkeys(filter(None, column))) for column in zip(*rows[:header_rows], strict=True)]
    lines = [f"| {' | '.join(row)} |" for row in [header, ["---"] * len(header), *rows[header_rows:]]]

    return "\n\n".join(filter(None, [clean(caption), "\n".join(lines)]))


# From here on, only the separate process: importing Docling takes seconds and hundreds of MB.


class Unreadable(Exception):
    """The file is at fault."""


def main() -> None:
    path, models = sys.argv[1:]
    # If memory runs out, Linux stops this process and not the service.
    Path("/proc/self/oom_score_adj").write_text("1000")

    with redirect_stdout(sys.stderr):  # Only the reply goes to the standard output.
        converter = _converter(Path(models))
        try:
            reply = _read(converter, path)
        except Unreadable as error:
            print(error, file=sys.stderr)
            sys.exit(UNREADABLE)
    json.dump(reply, sys.stdout)


def _converter(models: Path) -> Any:
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import HeadingHierarchyOptions, PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(
        artifacts_path=models,
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU),
        do_ocr=False,
        # What is typed and ticked in forms.
        extract_form_fields=True,
        # Without it, every heading has the same level.
        heading_hierarchy_options=HeadingHierarchyOptions(enabled=True),
    )
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )
    converter.initialize_pipeline(InputFormat.PDF)

    return converter


def _failed_pages(status: str, errors: list[Any]) -> list[int]:
    """The pages that could not be read. Raises Unreadable if none could, or RuntimeError if it is not the file."""
    if status == "success":
        return []

    reasons = "; ".join(f"page {error.page_no}, {error.category}: {error.error_message}" for error in errors)
    if re.search(r"memory|alloc|no space left", reasons, re.IGNORECASE):
        raise RuntimeError(f"Out of memory or disk space: {reasons}")
    pages = sorted({error.page_no for error in errors if error.page_no is not None})
    if status == "partial_success" and pages:
        return pages
    if any(error.category == "backend_failure" for error in errors):
        raise Unreadable(reasons)
    raise RuntimeError(f"Docling could not convert the file: {status}. {reasons}")


def _read(converter: Any, path: str) -> dict[str, Any]:
    from docling_core.types.doc import (
        FieldItem,
        ListItem,
        PictureItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )

    result = converter.convert(path, raises_on_error=False)
    if failed_pages := _failed_pages(result.status, result.errors):
        return {"blocks": [], "failed_pages": failed_pages}

    document = result.document
    # Items that are already part of another one, and everything inside them. A table's caption stays with it.
    done = {caption.cref for table in document.tables for caption in table.captions}
    pictures = set()  # The pictures, and everything inside them.

    blocks = []
    after_picture_text = False  # The last block is text of the same picture.
    for item, _ in document.iterate_items(traverse_pictures=True):
        parent = item.parent.cref if item.parent else None
        in_picture = parent in pictures
        if in_picture or isinstance(item, PictureItem):
            pictures.add(item.self_ref)
        if isinstance(item, PictureItem):
            after_picture_text = False
        if item.self_ref in done or parent in done:
            done.add(item.self_ref)
            continue

        kind, level, places = "text", 0, item.prov
        if isinstance(item, TableItem):
            grid = item.data.grid
            header_rows = 0
            while header_rows < len(grid) and any(cell.column_header for cell in grid[header_rows]):
                header_rows += 1
            done.update(cell.ref.cref for row in grid for cell in row if hasattr(cell, "ref"))
            rows = [[_cell_text(cell, document) for cell in row] for row in grid]
            kind, text = "table", table_markdown(rows, header_rows, item.caption_text(document))
        elif isinstance(item, FieldItem):
            done.add(item.self_ref)
            kind, text = "list_item", clean(_field_text(item, document))
            places = [place for part, _ in document.iterate_items(root=item) for place in part.prov]
        elif isinstance(item, TextItem):
            # Docling leaves a formula's `text` empty, because it could not write it in LaTeX.
            text = clean(item.text or item.orig)
            if text and (mark := CHECKBOXES.get(item.label)):
                kind, text = "list_item", f"{mark} {text}"
            elif isinstance(item, ListItem):
                kind, text = "list_item", clean(f"{item.marker} {text}") if text else ""
            # A heading inside a picture, such as a screenshot, is not one of the document.
            elif isinstance(item, (TitleItem, SectionHeaderItem)) and not in_picture and len(text) <= MAX_HEADING_CHARS:
                kind, level = "heading", getattr(item, "level", 1)
        else:
            continue

        if not text or not places:
            continue
        if in_picture and kind == "text" and after_picture_text:
            # The lines of a picture come one by one.
            blocks[-1]["text"] += f"\n{text}"
        else:
            pages = [place.page_no for place in places]
            blocks.append(asdict(Block(kind, text, min(pages), max(pages), level)))
            after_picture_text = in_picture and kind == "text"

    return {"blocks": blocks, "failed_pages": []}


def _field_text(item: Any, document: Any) -> str:
    """A form's field, or all those in a table's cell: "[x] Has pets" or "Full name: Ana Souza"."""
    names, values = [], []
    for part, _ in document.iterate_items(root=item):
        if mark := CHECKBOXES.get(part.label):
            values.append(mark)
        # A hint is a guess at the field's column, often wrong, and its text is also elsewhere.
        elif part.label != "field_hint" and (text := getattr(part, "text", "")):
            (values if part.label == "field_value" else names).append(text)
    name = " ".join(names)
    if not name or values in (["[x]"], ["[ ]"]):
        return " ".join([*values, name]).strip()

    return f"{name.rstrip(' :')}: {', '.join(values)}"


def _cell_text(cell: Any, document: Any) -> str:
    if not hasattr(cell, "ref"):
        return cell.text
    fields = _field_text(cell.ref.resolve(document), document)

    return fields if cell.text in fields else f"{cell.text} {fields}"


if __name__ == "__main__":
    main()
