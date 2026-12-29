import random
import re

import pytest

from app.chunk import MAX_CHARS, Chunk, chunk_blocks
from app.extract import Block


def heading(text: str, level: int, page: int = 1) -> Block:
    return Block("heading", text, page, page, level)


def text(text: str, page: int = 1) -> Block:
    return Block("text", text, page, page)


def test_nothing_gives_no_chunks() -> None:
    assert chunk_blocks([]) == []


def test_sections_are_never_mixed_and_know_their_headings() -> None:
    chunks = chunk_blocks(
        [
            text("Before."),
            heading("Contract", 1),
            text("Between two parties."),
            heading("Payment", 2, 2),
            text("Monthly.", 2),
            text("In euros.", 3),
            heading("Fines", 3, 3),
            text("Two percent.", 3),
            heading("Term", 2, 4),
            text("One year.", 4),
        ]
    )

    assert chunks == [
        Chunk("Before.", "", 1, 1),
        Chunk("Between two parties.", "Contract", 1, 1),
        Chunk("Monthly.\n\nIn euros.", "Contract > Payment", 2, 3),
        Chunk("Two percent.", "Contract > Payment > Fines", 3, 3),
        Chunk("One year.", "Contract > Term", 4, 4),
    ]
    assert chunks[0].text_with_headings == "Before."
    assert chunks[3].text_with_headings == "Contract > Payment > Fines\n\nTwo percent."


def test_headings_with_nothing_under_them_are_kept_as_text() -> None:
    chunks = chunk_blocks(
        [heading("ACME", 1), heading("Report", 1), heading("2026", 1), text("Text."), heading("End", 2)]
    )

    assert chunks == [Chunk("Report", "ACME", 1, 1), Chunk("Text.\n\nEnd", "2026", 1, 1)]


def test_list_items_are_joined_line_by_line() -> None:
    items = [Block("list_item", "- one", 1, 1), Block("list_item", "- two", 1, 1)]

    assert chunk_blocks([text("Items:"), *items])[0].text == "Items:\n\n- one\n- two"


def test_paragraphs_are_kept_whole_when_they_fit() -> None:
    paragraphs = [letter * 700 for letter in "abcde"]

    chunks = chunk_blocks([text(paragraph) for paragraph in paragraphs])

    assert [chunk.text for chunk in chunks] == [
        "\n\n".join(paragraphs[:2]),
        "\n\n".join(paragraphs[2:4]),
        paragraphs[4],
    ]


@pytest.mark.parametrize(
    "sentence",
    [
        "Nos termos do art. 5 da lei, o prazo é de 30 dias. ",
        "合同双方应当在三十天内付款。",
        "يجب على الطرفين الدفع خلال ثلاثين يوما؟ ",
        "दोनों पक्षों को तीस दिनों में भुगतान करना होगा। ",
    ],
)
def test_a_long_paragraph_is_cut_between_sentences_in_any_script(sentence: str) -> None:
    chunks = chunk_blocks([text((sentence * 200).strip())])

    assert len(chunks) > 1
    assert all(chunk.text.endswith(sentence.strip()) for chunk in chunks)
    assert all(chunk.text.startswith(sentence[:10]) for chunk in chunks)


def test_a_long_table_is_cut_between_rows_and_repeats_its_header() -> None:
    header = "Table 1: Sales\n\n| City | Amount |\n| --- | --- |"
    rows = [f"| City number {number} | {number * 100} |" for number in range(200)]

    chunks = chunk_blocks([Block("table", "\n".join([header, *rows]), 1, 1)])

    assert len(chunks) > 1
    assert all(chunk.text.startswith(header + "\n") for chunk in chunks)
    assert [row for chunk in chunks for row in chunk.text.removeprefix(header + "\n").splitlines()] == rows


@pytest.mark.parametrize(
    "table",
    [
        "| A | B |\n| --- | --- |\n| " + "word " * 1000 + "| b |",  # One huge row.
        "| " + "A" * 3000 + " |\n| --- |\n| a |",  # A huge header.
        "| " + "A" * 3000 + " |\n| --- |",  # Nothing else.
    ],
)
def test_tables_that_cannot_be_cut_between_rows_still_fit_and_lose_nothing(table: str) -> None:
    chunks = chunk_blocks([Block("table", table, 1, 1)])

    assert max(len(chunk.text) for chunk in chunks) <= MAX_CHARS
    joined = "".join(chunk.text for chunk in chunks)
    assert all(joined.count(word) >= table.count(word) for word in ("word", "A" * 100))


@pytest.mark.parametrize("seed", range(20))
def test_nothing_is_lost_and_sizes_are_kept_for_any_text(seed: int) -> None:
    rng = random.Random(seed)
    separators = [" ", ". ", ".\n", "\n", "\n\n", "。", ""]
    weights = [rng.random() ** 3 for _ in separators]

    def words() -> str:
        return "".join(
            "x" * rng.randint(1, 12) + rng.choices(separators, weights)[0] for _ in range(rng.randint(1, 800))
        ).strip()

    blocks = [heading(f"H{number}", rng.randint(1, 4)) if rng.random() < 0.3 else text(words()) for number in range(60)]

    chunks = chunk_blocks(blocks)

    def squeezed(parts: list[str]) -> str:
        return re.sub(r"\s", "", "".join(parts))

    assert max(len(chunk.text) for chunk in chunks) <= MAX_CHARS
    without_headings = re.sub(r"H\d+", "", squeezed([chunk.text for chunk in chunks]))
    assert without_headings == squeezed([block.text for block in blocks if block.kind == "text"])
    everything = " ".join(chunk.text_with_headings for chunk in chunks)
    assert all(re.search(rf"{block.text}\b", everything) for block in blocks if block.kind == "heading")
