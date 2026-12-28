import random
import re

import numpy as np
import pytest

from app.chunk import MAX_CHARS, MIN_CHARS, Chunk, _sentence_ends, chunk_pages

SUBJECTS = ["rent", "coral", "oven"]


def by_subject(texts: list[str]) -> np.ndarray:
    """The same vector for texts that name the same subject, with a little noise."""
    noise = np.random.default_rng(1)
    return np.array([[float(subject in text) + 0.1 + noise.uniform(0, 0.05) for subject in SUBJECTS] for text in texts])


def noise(texts: list[str]) -> np.ndarray:
    return np.random.default_rng(1).normal(size=(len(texts), 8))


def about(subject: str, sentences: int) -> str:
    return " ".join(
        f"Sentence number {number} says something about the {subject}, and it is long enough to stand alone."
        for number in range(sentences)
    )


def no_vectors(texts: list[str]) -> np.ndarray:
    raise AssertionError("No vectors are needed.")


def test_a_short_document_is_one_chunk_across_its_pages() -> None:
    assert chunk_pages(["", "First.", "", "Second."], no_vectors) == [Chunk("First.\nSecond.", 2, 4)]


def test_no_text_gives_no_chunks() -> None:
    assert chunk_pages([], no_vectors) == chunk_pages(["", " \n"], no_vectors) == []


def test_chunks_end_where_the_subject_changes() -> None:
    texts = [about("rent", 6), about("coral", 9), about("oven", 5)]

    # The second subject starts in the middle of the first page.
    chunks = chunk_pages([texts[0] + " " + texts[1], texts[2]], by_subject)

    assert chunks == [Chunk(texts[0], 1, 1), Chunk(texts[1], 1, 1), Chunk(texts[2], 2, 2)]


def test_a_subject_that_is_too_long_is_cut_between_sentences() -> None:
    text = about("rent", 60)

    chunks = chunk_pages([text], lambda texts: np.ones((len(texts), 3)))

    assert len(chunks) > 1
    assert " ".join(chunk.text for chunk in chunks) == text
    assert all(chunk.text.startswith("Sentence") and chunk.text.endswith(".") for chunk in chunks)


@pytest.mark.parametrize("seed", range(20))
def test_nothing_is_lost_and_sizes_are_kept_for_any_text(seed: int) -> None:
    rng = random.Random(seed)
    separators = [" ", ". ", ".\n", "\n", "\n\n", "。", ""]
    weights = [rng.random() ** 3 for _ in separators]
    text = "".join(
        "x" * rng.randint(1, 12) + rng.choices(separators, weights)[0] for _ in range(rng.randint(100, 5000))
    ).strip()

    chunks = chunk_pages([text], noise)

    assert re.sub(r"\s", "", "".join(chunk.text for chunk in chunks)) == re.sub(r"\s", "", text)
    assert max(len(chunk.text) for chunk in chunks) <= MAX_CHARS
    # A few characters less, for the spaces around a chunk.
    assert len(chunks) == 1 or min(len(chunk.text) for chunk in chunks) >= MIN_CHARS - 5


def test_text_without_any_break_is_still_cut() -> None:
    chunks = chunk_pages(["x" * 5000], noise)

    assert sum(len(chunk.text) for chunk in chunks) == 5000
    assert max(len(chunk.text) for chunk in chunks) <= MAX_CHARS


@pytest.mark.parametrize(
    ("before", "after"),
    [("nos termos do art.", "5 da lei"), ("nos termos do art.", "quinto"), ("deve observar:\n2.", "Pagamento")],
)
def test_abbreviations_and_list_numbers_do_not_end_a_sentence(before: str, after: str) -> None:
    text = "x" * 40 + f" {before} {after}. " + "Outra frase. " * 20

    first = text[: _sentence_ends(text)[0]].strip()

    assert first.endswith(f"{after}.")
