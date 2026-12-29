"""Step 2: the structure of a PDF (headings, paragraphs and tables, in reading order), with Docling.

Docling and its models are heavy, and run native code on files users upload. So it runs in a process of its own (this
module, as a program): a PDF that crashes or hangs it fails alone, and its memory is given back at the end.
"""

import json
import logging
import re
import subprocess
import sys
from contextlib import redirect_stdout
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

# Leaves time in INGEST_DEADLINE_SECONDS to download the file and embed its chunks.
MAX_SECONDS = 420
# How the program ends when the file is at fault. Any other error is about this service, such as missing models.
UNREADABLE = 2

# A longer "heading" is a paragraph that Docling took for one.
MAX_HEADING_CHARS = 200

CHINESE_JAPANESE = "\u3001-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff01-\uff60"

# One PDF at a time: Docling already uses every core, and about 2 GB of memory.
_one_at_a_time = Lock()


@dataclass(frozen=True)
class Block:
    """A heading, a paragraph, a list item, or a whole table in Markdown."""

    kind: Literal["heading", "text", "list_item", "table"]
    text: str
    start_page: int
    end_page: int
    # Of a heading: 1 is the highest.
    level: int = 0


def extract_blocks(path: Path, deadline: Deadline) -> list[Block]:
    """Nothing for a PDF without text, such as a scanned one. Repeated page headers and footers are left out."""
    if not _one_at_a_time.acquire(timeout=deadline.remaining(at_most=MAX_SECONDS)):
        raise Unavailable("Other PDFs are being read.")
    try:
        result = _run(path, deadline)
    finally:
        _one_at_a_time.release()

    if result.returncode == UNREADABLE:
        raise Rejected("The PDF could not be read: it is damaged or protected by a password.")
    if result.returncode < 0:  # Killed by a signal: it crashed, or used too much memory.
        raise Rejected("The PDF could not be read: it is damaged or too complex.")
    if result.returncode != 0:
        # The last line of a Python error, which is about the models or the installation and not about the document.
        reason = result.stderr.decode(errors="replace").strip().splitlines()[-1:]
        raise Unavailable(f"Docling could not start: {''.join(reason)}")

    reply = json.loads(result.stdout)
    if reply["failed_pages"]:
        logger.warning("Docling could not read the pages %s of a PDF.", reply["failed_pages"])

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


def main() -> None:
    path, models = sys.argv[1:]
    # If memory runs out, Linux stops this process and not the service.
    Path("/proc/self/oom_score_adj").write_text("1000")

    with redirect_stdout(sys.stderr):  # Only the reply goes to the standard output.
        converter = _converter(Path(models))
        try:
            reply = _read(converter, path)
        except Exception as error:
            print(type(error).__name__, file=sys.stderr)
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
        # Without it, every heading has the same level.
        heading_hierarchy_options=HeadingHierarchyOptions(enabled=True),
    )
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )
    converter.initialize_pipeline(InputFormat.PDF)

    return converter


def _read(converter: Any, path: str) -> dict[str, Any]:
    from docling_core.types.doc import ListItem, PictureItem, SectionHeaderItem, TableItem, TextItem, TitleItem

    result = converter.convert(path)
    document = result.document
    # A table's caption stays with it.
    captions = {caption.cref for table in document.tables for caption in table.captions}
    pictures = set()  # The pictures, and everything inside them.

    blocks = []
    after_picture_text = False  # The last block is text of the same picture.
    for item, _ in document.iterate_items(traverse_pictures=True):
        in_picture = item.parent is not None and item.parent.cref in pictures
        if in_picture or isinstance(item, PictureItem):
            pictures.add(item.self_ref)
        if isinstance(item, PictureItem):
            after_picture_text = False
        if item.self_ref in captions or not item.prov:
            continue

        kind, level = "text", 0
        if isinstance(item, TableItem):
            grid = item.data.grid
            header_rows = 0
            while header_rows < len(grid) and any(cell.column_header for cell in grid[header_rows]):
                header_rows += 1
            text = table_markdown(
                [[cell.text for cell in row] for row in grid], header_rows, item.caption_text(document)
            )
            kind = "table"
        elif isinstance(item, TextItem):
            text = clean(item.text)
            if isinstance(item, ListItem):
                kind, text = "list_item", clean(f"{item.marker} {text}") if text else ""
            # A heading inside a picture, such as a screenshot, is not one of the document.
            elif isinstance(item, (TitleItem, SectionHeaderItem)) and not in_picture and len(text) <= MAX_HEADING_CHARS:
                kind, level = "heading", getattr(item, "level", 1)
        else:
            continue

        if text and in_picture and kind == "text" and after_picture_text:
            # The lines of a picture come one by one.
            blocks[-1]["text"] += f"\n{text}"
        elif text:
            pages = [place.page_no for place in item.prov]
            blocks.append(asdict(Block(kind, text, min(pages), max(pages), level)))
            after_picture_text = in_picture and kind == "text"

    failed_pages = sorted({error.page_no for error in result.errors if error.page_no is not None})

    return {"blocks": blocks, "failed_pages": failed_pages}


if __name__ == "__main__":
    main()
