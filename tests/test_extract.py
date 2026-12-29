"""These run Docling, with the models in models/ (see the README): a few seconds each."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import extract
from app.deadline import Deadline
from app.errors import Rejected, Unavailable
from app.extract import Block
from tests.pdfs import form, lease, pdf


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


def test_forms_keep_what_was_typed_and_ticked_and_formulas_their_text(tmp_path: Path) -> None:
    texts = [block.text for block in blocks_of(tmp_path, form())]

    assert "Full name: Ana Souza" in texts
    assert "[x] The tenant has pets" in texts
    assert "[ ] The tenant smokes" in texts
    assert "| Kitchen | Good | [x] |\n| Bathroom | Damaged | [ ] |" in "\n".join(texts)
    assert any(text.startswith("I = P × r × t / 365") for text in texts)
    assert " ".join(texts).count("Ana Souza") == " ".join(texts).count("[x] The tenant") == 1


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

    with pytest.raises(Unavailable, match="Docling failed"):
        blocks_of(tmp_path, pdf("a"))


def ending_with(monkeypatch: pytest.MonkeyPatch, code: int, reply: bytes = b"") -> None:
    """Docling, faked."""
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **options: subprocess.CompletedProcess(args, code, reply, b"the reason")
    )


@pytest.mark.parametrize(("code", "error"), [(-11, Rejected), (2, Rejected), (-9, Unavailable), (1, Unavailable)])
def test_only_the_files_own_faults_are_final_and_all_are_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, code: int, error: type[Exception]
) -> None:
    ending_with(monkeypatch, code)

    with pytest.raises(error):
        blocks_of(tmp_path, b"")
    assert "the reason" in caplog.text


def test_a_pdf_with_unreadable_pages_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ending_with(monkeypatch, 0, b'{"blocks": [], "failed_pages": [3, 7]}')

    with pytest.raises(Rejected, match="could not be read: 3, 7."):
        blocks_of(tmp_path, b"")


def failure(category: str, page: int | None = None, message: str = "bad") -> SimpleNamespace:
    return SimpleNamespace(category=category, page_no=page, error_message=message)


def test_doclings_errors_tell_who_is_at_fault() -> None:
    assert extract._failed_pages("success", []) == []
    pages = [failure("backend_failure", 7), failure("inference_failure", 3), failure("inference_failure", 3)]
    assert extract._failed_pages("partial_success", pages) == [3, 7]
    with pytest.raises(extract.Unreadable):
        extract._failed_pages("failure", [failure("backend_failure")])
    for errors in ([failure("unknown")], [failure("inference_failure", 1, "can't allocate memory")], []):
        with pytest.raises(RuntimeError):
            extract._failed_pages("failure", errors)
    with pytest.raises(RuntimeError, match="memory"):
        extract._failed_pages("partial_success", [failure("inference_failure", 1, "DefaultCPUAllocator: no memory")])


def test_a_pdf_that_hangs_is_stopped_and_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_SECONDS", 0.01)

    with pytest.raises(Rejected, match="too long"):
        blocks_of(tmp_path, pdf("a"))


def test_running_out_of_time_is_worth_another_try(tmp_path: Path) -> None:
    with pytest.raises(Unavailable):
        blocks_of(tmp_path, pdf("a"), seconds=0.01)


def test_waiting_for_another_pdf_goes_back_to_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_WAIT_SECONDS", 0.01)

    with extract.turn_to_read(), pytest.raises(Unavailable) as error, extract.turn_to_read():
        pass

    assert error.value.retry_after == extract.RETRY_AFTER_SECONDS
    with extract.turn_to_read():  # Free again.
        pass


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
        ("informa\u00adtion informa\u00ad\ntion \ufeffzero\u200bwidth", "information information zerowidth"),
        ("می\u200cخواهم", "می\u200cخواهم"),  # Persian and Hindi need this one.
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
