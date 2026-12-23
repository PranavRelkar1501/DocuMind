"""The core vocabulary, as plain immutable data. No I/O anywhere in domain/."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SourceDocument:
    """A published document as the source (the CMS) gives it."""

    space: str
    slug: str
    title: str
    body: str
    version: int
    url: str = ""


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    heading: str  # "Title > Section > Subsection": where the chunk sits
    text: str

    def embedding_text(self) -> str:
        # The heading path rides along with the text, so a chunk that only
        # says "restart it" still carries what "it" is when it is embedded.
        return f"{self.heading}\n\n{self.text}"


@dataclass(frozen=True)
class Hit:
    """A chunk found by search, with where it came from."""

    chunk_id: str
    space: str
    slug: str
    title: str
    heading: str
    text: str
    url: str
    score: float  # fused rank score: higher is better, only comparable within one query
    similarity: float | None = None  # cosine similarity from vector search, if it found this


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Answer:
    text: str
    citations: list[Hit] = field(default_factory=list)
    answered: bool = True  # False when retrieval found nothing relevant enough
    usage: Usage = field(default_factory=Usage)
    cached: bool = False  # served from the answer cache: no LLM call this time
