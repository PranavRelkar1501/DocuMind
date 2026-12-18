"""DocumentSource over the PVR CMS REST API.

Reads published content anonymously (the CMS only shows published items to
anonymous callers), so DocuMind needs no CMS credentials and can never index
a draft. Follows the CMS's keyset cursors page by page.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx

from documind.domain.models import SourceDocument


class CmsSource:
    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=10.0)

    async def published(self) -> AsyncIterator[SourceDocument]:
        spaces = await self._get(f"{self._base}/api/v1/spaces")
        for space in spaces:
            key = space["key"]
            cursor: str | None = None
            while True:
                params: dict[str, str | int] = {
                    "status": "published",
                    "limit": 100,
                    **({"cursor": cursor} if cursor else {}),
                }
                page = await self._get(f"{self._base}/api/v1/spaces/{key}/content", params)
                for item in page["items"]:
                    yield SourceDocument(
                        space=key,
                        slug=item["slug"],
                        title=item["title"],
                        body=item["body"],
                        version=item["version"],
                        url=f"{self._base}/api/v1/spaces/{key}/content/{item['slug']}",
                    )
                cursor = page["next_cursor"]
                if cursor is None:
                    break

    async def _get(self, url: str, params: dict[str, str | int] | None = None) -> Any:
        response = await self._client.get(url, params=params)
        response.raise_for_status()
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
