"""Step 3: chunks that follow the document's structure.

A chunk never mixes two sections, and knows the headings it is under. Inside a section, whole paragraphs, list items
and tables are joined up to the maximum size; only one that is too long by itself is cut.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from app.extract import Block

# About 400 tokens: small enough to answer a precise question.
MAX_CHARS = 1600

# Where a long paragraph can be cut, from best to worst. A sentence does not end at "1. ", which starts a list item,
# nor at a dot before a lowercase letter or a digit, which is usually an abbreviation ("art. 5"), unless the line ends.
# The second part has the marks of other scripts: Chinese and Japanese, Arabic and Urdu, Hindi, Burmese, Amharic.
SENTENCE_END = re.compile(
    r"(?<!\b\d)(?<!\b\d\d)[.!?…][\"'”’»)]*(?:\s*\n|\s(?=[^\sa-zß-öø-ÿ0-9]))|[。！？؟۔।॥။።][\"'”’»」』）)]*",
)
LINE_END = re.compile(r"\n")
WORD_END = re.compile(r"\s")

TABLE_HEADER = re.compile(r"\A.*?^\| ---.*?$\n?", re.DOTALL | re.MULTILINE)


@dataclass(frozen=True)
class Chunk:
    text: str
    # The path to the chunk's section, such as "Contract > Payment > Fines". Empty before the first heading.
    headings: str
    start_page: int
    end_page: int

    @property
    def text_with_headings(self) -> str:
        """What the vector is made from: a passage often only makes sense under its headings."""
        return f"{self.headings}\n\n{self.text}" if self.headings else self.text


def chunk_blocks(blocks: list[Block]) -> list[Chunk]:
    chunks = []
    for path, section in _sections(_without_empty_headings(blocks)):
        headings = " > ".join(path)
        previous = None
        for piece in (piece for block in section for piece in _pieces(block)):
            separator = "\n" if previous and previous.kind == piece.kind == "list_item" else "\n\n"
            if previous and len(chunks[-1].text) + len(separator) + len(piece.text) <= MAX_CHARS:
                chunks[-1] = replace(
                    chunks[-1],
                    text=chunks[-1].text + separator + piece.text,
                    # Reading order can go back a page, for example around a footnote.
                    start_page=min(chunks[-1].start_page, piece.start_page),
                    end_page=max(chunks[-1].end_page, piece.end_page),
                )
            else:
                chunks.append(Chunk(piece.text, headings, piece.start_page, piece.end_page))
            previous = piece

    return chunks


def _without_empty_headings(blocks: list[Block]) -> list[Block]:
    """Turn headings with nothing under them into text, or they would be in no chunk. Cover pages have many."""
    kept = []
    for block in reversed(blocks):
        following = kept[-1] if kept else None
        if block.kind == "heading" and (
            following is None or (following.kind == "heading" and following.level <= block.level)
        ):
            block = replace(block, kind="text", level=0)
        kept.append(block)

    return kept[::-1]


def _sections(blocks: list[Block]) -> Iterator[tuple[list[str], list[Block]]]:
    """The blocks under each heading, with the headings above them."""
    path: list[Block] = []
    section: list[Block] = []
    for block in blocks:
        if block.kind != "heading":
            section.append(block)
            continue
        if section:
            yield [heading.text for heading in path], section
        section = []
        path = [heading for heading in path if heading.level < block.level] + [block]
    if section:
        yield [heading.text for heading in path], section


def _pieces(block: Block) -> list[Block]:
    """The block, cut into pieces that fit in a chunk."""
    if len(block.text) <= MAX_CHARS:
        return [block]
    texts = _cut_table(block.text) if block.kind == "table" else _cut(block.text, MAX_CHARS)

    return [replace(block, text=text) for text in texts]


def _cut_table(text: str) -> list[str]:
    """Cut between rows, with the caption and the header row repeated in every piece."""
    match = TABLE_HEADER.match(text)
    header = match.group().rstrip("\n") if match else ""
    if not match or len(header) > MAX_CHARS // 2:  # Repeating it would leave no space for the rows.
        return _cut(text, MAX_CHARS)

    pieces = []
    rows = ""
    space = MAX_CHARS - len(header) - 1
    for line in text[match.end() :].splitlines():
        # A row that is too long alone is cut like a paragraph.
        for row in [line] if len(line) <= space else _cut(line, space):
            if rows and len(rows) + 1 + len(row) > space:
                pieces.append(f"{header}\n{rows}")
                rows = ""
            rows += f"\n{row}" if rows else row
    if rows:
        pieces.append(f"{header}\n{rows}")

    return pieces or _cut(text, MAX_CHARS)


def _cut(text: str, size: int) -> list[str]:
    """Pieces of at most `size` characters, ending at a sentence, or else a line, or else a word."""
    pieces = []
    while len(text) > size:
        # Not in the first half, to avoid tiny pieces.
        end = next(
            (
                matches[-1].end()
                for pattern in (SENTENCE_END, LINE_END, WORD_END)
                if (matches := list(pattern.finditer(text, size // 2, size)))
            ),
            size,
        )
        pieces.append(text[:end].strip())
        text = text[end:].strip()

    return [piece for piece in [*pieces, text] if piece]
