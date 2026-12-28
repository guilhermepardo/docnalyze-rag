"""Step 3: semantic chunking. The text is cut where its subject changes, not at a fixed length.

Every sentence gets a vector, and chunks end between the neighbouring sentences that are the least alike.
"""

import math
import re
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

# At most about 400 tokens: small enough to answer a precise question. At least a short paragraph, to make sense alone.
MIN_CHARS = 300
MAX_CHARS = 1600

# Sentences are joined up to the minimum, so a heading stays with its text. Much more would join two subjects. The
# maximum is for text without sentences, such as tables. It must not be over MAX_CHARS - 2 * MIN_CHARS, or there may be
# no gap where a chunk can end.
MIN_SENTENCE_CHARS = 30
MAX_SENTENCE_CHARS = 800

# A cut is worth making where two sentences are this many standard deviations less alike than the document's average.
# Lower it for more, smaller chunks.
THRESHOLD = 0.5

# A paragraph or a sentence. Not "1. ", which starts a list item, nor a dot before a lowercase letter or a digit, which
# is usually an abbreviation ("art. 5"), unless the line ends there.
SENTENCE_END = re.compile(
    r"\n\n|(?<!\b\d)(?<!\b\d\d)[.!?…][\"'”’)]*(?:\s*\n|\s(?=[^\sa-zß-öø-ÿ0-9]))|[。！？]",
)
LINE_END = re.compile(r"\n")
WORD_END = re.compile(r"\s")


@dataclass(frozen=True)
class Chunk:
    text: str
    start_page: int
    end_page: int


def chunk_pages(pages: list[str], embed: Callable[[list[str]], np.ndarray]) -> list[Chunk]:
    """`embed` returns one row per text."""
    text = ""
    starts, numbers = [], []  # Where each page with text starts in `text`, and its number.
    for number, page in enumerate(pages, start=1):
        if page.strip():
            text += "\n" if text else ""
            starts.append(len(text))
            numbers.append(number)
            text += page

    def page_at(position: int) -> int:
        return numbers[max(bisect_right(starts, position) - 1, 0)]

    chunks = []
    start = 0
    for end in _chunk_ends(text, embed):
        piece = text[start:end]
        if stripped := piece.strip():
            first = start + len(piece) - len(piece.lstrip())
            chunks.append(Chunk(stripped, page_at(first), page_at(first + len(stripped) - 1)))
        start = end

    return chunks


def _chunk_ends(text: str, embed: Callable[[list[str]], np.ndarray]) -> list[int]:
    if len(text) < 2 * MIN_CHARS:  # Too short to cut: save the vectors.
        return [len(text)]

    ends = _sentence_ends(text)
    sentences = [text[start:end].strip() for start, end in zip([0, *ends], ends, strict=False)]
    # The model refuses empty texts.
    alike = _similarities(embed([sentence or "-" for sentence in sentences]))
    # What each cut is worth: more the less alike its two sides are, and negative where the subject continues.
    worth = alike.mean() - THRESHOLD * alike.std() - alike

    return _best_cuts([0, *ends], worth.tolist())


def _best_cuts(positions: list[int], worth: list[float]) -> list[int]:
    """The chunk ends with the highest total worth among those that keep every chunk within the size limits.

    All cuts are chosen together, because each one limits where the next can be. `positions[i]` is where a chunk may
    end, and `worth[i - 1]` what ending it there adds; the first and last positions are the text's own.
    """
    last = len(positions) - 1
    best = [0.0] + [-math.inf] * last  # The highest worth of the text up to each position.
    previous = [0] * (last + 1)  # Where the last chunk of that text starts.
    for end in range(1, last + 1):
        for start in range(end - 1, -1, -1):
            size = positions[end] - positions[start]
            if size > MAX_CHARS:
                break
            if size >= MIN_CHARS and best[start] > best[end]:
                best[end], previous[end] = best[start], start
        if end < last:
            best[end] += worth[end - 1]

    ends = []
    while last > 0:
        ends.append(positions[last])
        last = previous[last]

    return ends[::-1]


def _sentence_ends(text: str) -> list[int]:
    ends = []
    start = 0
    while len(text) - start > MIN_SENTENCE_CHARS:
        low, high = start + MIN_SENTENCE_CHARS, start + MAX_SENTENCE_CHARS
        if match := SENTENCE_END.search(text, low, high):
            start = match.end()
        elif len(text) <= high:
            break
        else:
            # The last line or word that fits.
            start = next(
                (matches[-1].end() for end in (LINE_END, WORD_END) if (matches := list(end.finditer(text, low, high)))),
                high,
            )
        ends.append(start)

    return ends if ends and ends[-1] == len(text) else [*ends, len(text)]


def _similarities(vectors: np.ndarray) -> np.ndarray:
    """The cosine similarity of each sentence and the next one."""
    vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    return (vectors[:-1] * vectors[1:]).sum(axis=1)
