"""DocumentSource over markdown files on disk: the eval corpus, and the seed
script that loads files into the CMS. A second adapter for the same port."""

import re
from collections.abc import AsyncIterator, Iterable
from pathlib import Path

from documind.domain.models import SourceDocument

_HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)


def read_markdown(path: Path) -> tuple[str, str, str]:
    """(slug, title, body) for one file. The first `# ` heading becomes the
    title and is removed from the body, which stores it separately."""
    text = path.read_text(encoding="utf-8")
    heading = _HEADING.search(text)
    title = heading.group(1).strip() if heading else path.stem
    if heading:
        text = text.replace(heading.group(0), "", 1).lstrip()
    slug = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")
    return slug[:200], title[:300], text


class FileSource:
    def __init__(self, space: str, paths: Iterable[Path]) -> None:
        self._space = space
        self._paths = sorted(paths)

    async def published(self) -> AsyncIterator[SourceDocument]:
        for path in self._paths:
            slug, title, body = read_markdown(path)
            yield SourceDocument(self._space, slug, title, body, version=1, url=str(path))
