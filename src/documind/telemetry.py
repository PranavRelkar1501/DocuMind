"""OpenTelemetry tracing, configured from the standard OTEL_* variables.

    OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318   # any OTLP/HTTP backend
    OTEL_SERVICE_NAME=documind                        # default

Without an endpoint nothing is exported, and the OpenTelemetry API stays a
no-op: spans cost almost nothing, so the code is instrumented unconditionally.
The services import only the API (`trace.get_tracer`), never the SDK, so
they don't know or care whether anything is listening.
"""

import os
from typing import Any

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.trace import Span, TracerProvider

tracer = trace.get_tracer("documind")


def setup_tracing(app: FastAPI) -> bool:
    """Export spans over OTLP/HTTP and trace every request and outgoing HTTP call."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    os.environ.setdefault("OTEL_SERVICE_NAME", "documind")
    provider = TracerProvider(resource=Resource.create())  # reads OTEL_SERVICE_NAME etc.
    # Batched, in a background thread: a slow or dead collector never slows a request.
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    instrument_app(app, provider)
    HTTPXClientInstrumentor().instrument()  # Gemini and CMS calls become child spans
    return True


# Attributes the HTTP instrumentation fills with the full URL. /search?q=... would
# put what users typed into every trace, so the query string is cut off.
_URL_ATTRIBUTES = ("http.url", "http.target", "url.full")


def _drop_query_string(span: Span, scope: dict[str, Any]) -> None:
    if not span.is_recording():
        return
    path = scope.get("path", "")
    for key in _URL_ATTRIBUTES:
        span.set_attribute(key, path)
    if scope.get("query_string"):
        span.set_attribute("url.query", "[redacted]")


def instrument_app(app: FastAPI, provider: TracerProvider) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        excluded_urls="healthz,readyz",  # probes every few seconds would drown real traces
        exclude_spans=["send", "receive"],  # ASGI-internal: noise, not steps
        server_request_hook=_drop_query_string,
    )


def current_trace_id() -> str:
    """For log lines, so a log entry leads straight to its trace."""
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else "-"
