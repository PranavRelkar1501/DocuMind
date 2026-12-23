"""HTTP API: /ask (answer with citations), /search (retrieval only), /sync (admin)."""

import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from documind.container import Container, build, make_engine
from documind.domain.models import Hit
from documind.ports import LLMUnavailable
from documind.settings import get_settings
from documind.telemetry import current_trace_id, setup_tracing

log = logging.getLogger("documind")

Space = Field(default=None, pattern=r"^[a-z0-9-]{1,64}$", description="Limit to one CMS space")


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    space: str | None = Space
    sources: int = Field(default=5, ge=1, le=10)


class SourceOut(BaseModel):
    number: int
    space: str
    slug: str
    title: str
    heading: str
    url: str
    excerpt: str
    similarity: float | None


class AskResponse(BaseModel):
    answer: str
    answered: bool
    citations: list[SourceOut]
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cached: bool


class SearchResponse(BaseModel):
    results: list[SourceOut]


def _out(hits: list[Hit]) -> list[SourceOut]:
    return [
        SourceOut(
            number=i,
            space=h.space,
            slug=h.slug,
            title=h.title,
            heading=h.heading,
            url=h.url,
            excerpt=h.text[:400],
            similarity=round(h.similarity, 3) if h.similarity is not None else None,
        )
        for i, h in enumerate(hits, start=1)
    ]


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


def create_app(container_factory: Callable[[], Container] | None = None) -> FastAPI:
    """Real adapters by default; tests pass a factory that returns fakes."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if container_factory:
            app.state.container = container_factory()
            yield
            return
        settings = get_settings()
        engine = make_engine(settings)
        app.state.container = build(settings, engine)
        app.state.engine = engine
        yield
        for closer in app.state.container.closers:
            await closer.aclose()
        await engine.dispose()

    app = FastAPI(title="DocuMind", version="0.1.0", lifespan=lifespan)

    @app.post("/api/v1/ask", tags=["rag"])
    async def ask(body: AskRequest, request: Request, container: ContainerDep) -> AskResponse:
        answerer = container.answerer()
        if answerer is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No LLM configured")
        if container.rate_limiter:
            # Per client address. Behind a proxy this must be the forwarded
            # address (uvicorn --proxy-headers), or every user shares one limit.
            client = request.client.host if request.client else "unknown"
            if retry_after := await container.rate_limiter.hit(client):
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "Too many questions: slow down",
                    {"Retry-After": str(retry_after)},
                )
        started = time.perf_counter()
        try:
            answer = await answerer.ask(body.question, body.space, body.sources)
        except LLMUnavailable as err:
            headers = {"Retry-After": str(err.retry_after)} if err.retry_after else None
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(err), headers) from None
        latency = int((time.perf_counter() - started) * 1000)
        log.info(
            "ask answered=%s cached=%s sources=%d in=%d out=%d ms=%d trace=%s",
            answer.answered,
            answer.cached,
            len(answer.citations),
            answer.usage.input_tokens,
            answer.usage.output_tokens,
            latency,
            current_trace_id(),
        )
        return AskResponse(
            answer=answer.text,
            answered=answer.answered,
            citations=_out(answer.citations),
            input_tokens=answer.usage.input_tokens,
            output_tokens=answer.usage.output_tokens,
            latency_ms=latency,
            cached=answer.cached,
        )

    @app.get("/api/v1/search", tags=["rag"])
    async def search(
        container: ContainerDep,
        q: Annotated[str, Query(min_length=2, max_length=500)],
        space: Annotated[str | None, Query(pattern=r"^[a-z0-9-]{1,64}$")] = None,
        limit: Annotated[int, Query(ge=1, le=20)] = 5,
    ) -> SearchResponse:
        """Retrieval only, no LLM: free, fast, and shows what /ask would be given."""
        hits = await container.retriever.search(q, limit, space)
        return SearchResponse(results=_out(hits))

    @app.post("/api/v1/sync", tags=["admin"])
    async def sync(
        container: ContainerDep, x_admin_key: Annotated[str | None, Header()] = None
    ) -> dict[str, int]:
        if not container.is_admin(x_admin_key):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or wrong X-Admin-Key")
        report = await container.sync()
        return report.__dict__

    @app.get("/healthz", tags=["ops"])
    async def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    async def readiness(request: Request) -> dict[str, str]:
        engine = getattr(request.app.state, "engine", None)
        if engine is not None:
            try:
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
            except Exception:  # noqa: BLE001 - any failure means not ready
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable"
                ) from None
        return {"status": "ready"}

    return app


def app() -> FastAPI:
    """`uvicorn --factory documind.api:app`"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    application = create_app()
    if setup_tracing(application):
        log.info("tracing: exporting spans over OTLP")
    return application
