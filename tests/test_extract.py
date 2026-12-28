from pathlib import Path

import pytest

from app import extract
from app.deadline import Deadline
from app.errors import Rejected, Unavailable
from tests.pdfs import pdf


def pages_of(tmp_path: Path, content: bytes, seconds: float = 30) -> list[str]:
    path = tmp_path / "file.pdf"
    path.write_bytes(content)

    return extract.extract_pages(path, Deadline(seconds))


def test_each_page_gives_its_text(tmp_path: Path) -> None:
    assert pages_of(tmp_path, pdf("First page\nsecond line", "", "Olá, ação")) == [
        "First page\nsecond line",
        "",
        "Olá, ação",
    ]


@pytest.mark.parametrize("content", [b"", b"not a pdf", pdf("secret", password="hidden")])
def test_unreadable_files_are_rejected(tmp_path: Path, content: bytes) -> None:
    with pytest.raises(Rejected, match="could not be read"):
        pages_of(tmp_path, content)


def test_a_pdf_that_hangs_is_stopped_and_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_SECONDS", 0.01)

    with pytest.raises(Rejected, match="too long"):
        pages_of(tmp_path, pdf("a"))


def test_running_out_of_time_is_worth_another_try(tmp_path: Path) -> None:
    with pytest.raises(Unavailable):
        pages_of(tmp_path, pdf("a"), seconds=0.01)


def test_text_is_cleaned_for_postgres_and_reading() -> None:
    assert extract.clean("  hy\ufffe\r\nphen \x00 a\t b \r\n\r\n\r\n\r\nc\ud800 ") == "hyphen a b\n\nc"
