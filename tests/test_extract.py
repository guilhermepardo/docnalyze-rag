"""These run Docling, with the models in models/ (see the README): a few seconds each."""

import subprocess
import threading
from pathlib import Path

import pytest

from app import extract
from app.deadline import Deadline
from app.errors import Rejected, Unavailable
from app.extract import Block
from tests.pdfs import lease, pdf


def blocks_of(tmp_path: Path, content: bytes, seconds: float = 60) -> list[Block]:
    path = tmp_path / "file.pdf"
    path.write_bytes(content)

    return extract.extract_blocks(path, Deadline(seconds))


def test_headings_paragraphs_and_tables_are_recognised(tmp_path: Path) -> None:
    blocks = blocks_of(tmp_path, lease())

    assert [(block.text, block.level, block.start_page) for block in blocks if block.kind == "heading"] == [
        ("1 Property", 1, 1),
        ("1.1 Furniture", 2, 1),
        ("2 Payments", 1, 2),
    ]
    assert [block.text for block in blocks if block.kind == "table"] == [
        "| Month | Rent | Fee |\n| --- | --- | --- |\n| January | 1,000 | 50 |\n| February | 1,100 | 55 |"
    ]
    assert any(block.text.startswith("The apartment is in São Paulo.") for block in blocks if block.kind == "text")


def test_a_pdf_without_text_gives_nothing(tmp_path: Path) -> None:
    assert blocks_of(tmp_path, pdf("")) == []


def test_a_very_short_pdf_keeps_its_text(tmp_path: Path) -> None:
    assert "Some text" in " ".join(block.text for block in blocks_of(tmp_path, pdf("Some text.")))


@pytest.mark.parametrize("content", [b"", b"not a pdf", pdf("secret", password="hidden")])
def test_unreadable_files_are_rejected(tmp_path: Path, content: bytes) -> None:
    with pytest.raises(Rejected, match="could not be read"):
        blocks_of(tmp_path, content)


def test_missing_models_are_not_the_files_fault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MODELS", tmp_path / "nothing")

    with pytest.raises(Unavailable, match="could not start"):
        blocks_of(tmp_path, pdf("a"))


def test_a_crash_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *args, **options: subprocess.CompletedProcess(args, -11, b"", b""))

    with pytest.raises(Rejected, match="too complex"):
        blocks_of(tmp_path, pdf("a"))


def test_a_pdf_that_hangs_is_stopped_and_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_SECONDS", 0.01)

    with pytest.raises(Rejected, match="too long"):
        blocks_of(tmp_path, pdf("a"))


def test_running_out_of_time_is_worth_another_try(tmp_path: Path) -> None:
    with pytest.raises(Unavailable):
        blocks_of(tmp_path, pdf("a"), seconds=0.01)


def test_waiting_too_long_for_another_pdf_is_worth_another_try(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    busy = threading.Lock()
    busy.acquire()
    monkeypatch.setattr(extract, "_one_at_a_time", busy)

    with pytest.raises(Unavailable):
        blocks_of(tmp_path, pdf("a"), seconds=0.01)


def test_text_is_cleaned_for_postgres_and_reading() -> None:
    assert extract.clean("  hyphen \x00 a\t b \r\n\n\n\nc\ud800 ") == "hyphen a b\n\nc"


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("尊 重种族、 民族 2030 年", "尊重种族、民族 2030 年"),
        ("이 계약은 유효하다", "이 계약은 유효하다"),
        ("Term . . . . . . . . 12", "Term … 12"),
        ("Term.......... 12", "Term… 12"),
        ("Wait... what", "Wait... what"),
        ("-" * 120, ""),
        ("Total: 10\n" + "=" * 40 + "\nName: ________ (tenant)", "Total: 10\n\nName: (tenant)"),
        ("pre-paid -- *now* --- 2025-05-29", "pre-paid -- *now* --- 2025-05-29"),
    ],
)
def test_layout_leftovers_are_removed(text: str, cleaned: str) -> None:
    assert extract.clean(text) == cleaned


def test_a_table_is_written_as_markdown_with_one_header() -> None:
    rows = [["Year", "Sales", "Sales"], ["Year", "North", "South"], ["2025", "a|b", "2\n3"]]

    assert extract.table_markdown(rows, 2, "Table 1") == (
        "Table 1\n\n| Year | Sales North | Sales South |\n| --- | --- | --- |\n| 2025 | a\\|b | 2 3 |"
    )
    assert extract.table_markdown([["", ""]], 0) == extract.table_markdown([], 0) == ""
