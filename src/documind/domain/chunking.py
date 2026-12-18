"""Split a markdown document into chunks that each make sense on their own.

Strategy (see docs/adr/0002):
1. Split at headings, so a chunk never straddles two topics, and remember the
   heading path ("Title > Section > Subsection").
2. Pack whole paragraphs into chunks of at most `max_chars`, so sentences
   aren't cut in half. A paragraph longer than that is split at sentence ends.
3. Repeat the last paragraph of a chunk at the start of the next (overlap),
   so an answer that spans the boundary is still found in one piece.
"""

import re

from documind.domain.models import Chunk

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^(```|~~~)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _sections(title: str, body: str) -> list[tuple[str, list[str]]]:
    """(heading path, paragraphs) per section. Code blocks stay whole."""
    path: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = []
    paragraphs: list[str] = []
    current: list[str] = []
    in_code = False

    def heading_path() -> str:
        return " > ".join([title, *(text for _, text in path)])

    def end_paragraph() -> None:
        if current and "".join(current).strip():
            paragraphs.append("\n".join(current).strip())
        current.clear()

    def end_section() -> None:
        end_paragraph()
        if paragraphs:
            sections.append((heading_path(), paragraphs.copy()))
        paragraphs.clear()

    for line in body.splitlines():
        if _FENCE.match(line.strip()):
            in_code = not in_code
            current.append(line)
            continue
        heading = None if in_code else _HEADING.match(line)
        if heading:
            end_section()
            level = len(heading.group(1))
            path = [(lvl, text) for lvl, text in path if lvl < level]
            path.append((level, heading.group(2)))
        elif not in_code and not line.strip():
            end_paragraph()
        else:
            current.append(line)
    end_section()
    return sections


def _fit(paragraph: str, max_chars: int) -> list[str]:
    """A paragraph as pieces of at most max_chars, cut at sentence ends where possible."""
    if len(paragraph) <= max_chars:
        return [paragraph]
    pieces: list[str] = []
    piece = ""
    for sentence in _SENTENCE_END.split(paragraph):
        while len(sentence) > max_chars:  # one enormous "sentence": hard cut
            if piece:
                pieces.append(piece)
                piece = ""
            pieces.append(sentence[:max_chars])
            sentence = sentence[max_chars:]
        if piece and len(piece) + 1 + len(sentence) > max_chars:
            pieces.append(piece)
            piece = sentence
        else:
            piece = f"{piece} {sentence}".strip()
    if piece:
        pieces.append(piece)
    return pieces


def chunk_markdown(title: str, body: str, max_chars: int = 1200) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, paragraphs in _sections(title, body):
        parts = [piece for p in paragraphs for piece in _fit(p, max_chars)]
        current: list[str] = []
        for part in parts:
            if current and len("\n\n".join([*current, part])) > max_chars:
                chunks.append(Chunk(len(chunks), heading, "\n\n".join(current)))
                overlap = current[-1]
                fits = len(overlap) + 2 + len(part) <= max_chars
                current = [overlap] if fits else []
            current.append(part)
        if current:
            chunks.append(Chunk(len(chunks), heading, "\n\n".join(current)))
    if not chunks and title.strip():
        chunks.append(Chunk(0, title, title))  # a title-only document is still findable
    return chunks
