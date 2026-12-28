"""What AgentPay reports about itself: metrics for Prometheus and traces for OpenTelemetry.

Metrics are served at GET /metrics. Labels are a few fixed words, never an id, an amount or a
person, so there are few time series and nothing private in them.

Traces are sent only when OTEL_EXPORTER_OTLP_ENDPOINT is set. One purchase is then one trace,
from the chat through the Guard to Conduit, which reports to the same collector.
"""

import os
import time

from fastapi import FastAPI, Response
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

tracer = trace.get_tracer("agentpay")

BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    15.0,
    30.0,
    45.0,
    60.0,
    90.0,
)
QUIET_PATHS = {"/healthz", "/metrics"}

HTTP_REQUESTS = Counter(
    "agentpay_http_requests_total", "HTTP requests", ["service", "method", "route", "status"]
)
HTTP_SECONDS = Histogram(
    "agentpay_http_request_duration_seconds",
    "HTTP request time",
    ["service", "method", "route"],
    buckets=BUCKETS,
)
# Everything that matters about money and permission goes into the audit record, so counting
# its entries counts decisions, approvals, payments and revocations in one place.
RECORD = Counter("agentpay_record_total", "Audit record entries", ["event", "state"])
TOOL_CALLS = Counter("agentpay_tool_calls_total", "Tools the model called", ["tool", "outcome"])
CHAT_TURNS = Counter("agentpay_chat_turns_total", "Messages the assistant answered", ["outcome"])
UNFINISHED = Gauge("agentpay_unfinished_checkouts", "Reserved and not yet settled", ["state"])

# A series that first appears already at 1 shows no rise, so the known ones start at 0.
for event, states in {
    "checkout.decided": ("reserved", "approval_needed", "refused"),
    "approval.given": ("",),
    "approval.rejected": ("",),
    "payment.captured": ("",),
    "payment.failed": ("",),
    "key.enrolled": ("",),
    "key.revoked": ("",),
    "mandate.added": ("",),
    "mandate.revoked": ("",),
}.items():
    for state in states:
        RECORD.labels(event, state)
for tool in ("search_products", "add_to_cart", "request_checkout"):
    for outcome in ("ok", "error"):
        TOOL_CALLS.labels(tool, outcome)
for outcome in ("end_turn", "failed"):
    CHAT_TURNS.labels(outcome)


class Metrics:
    """Counts and times every HTTP request. Plain ASGI, so streamed replies pass untouched."""

    def __init__(self, app, service: str):
        self.app, self.service = app, service

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in QUIET_PATHS:
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        status = 500  # if the app raises before answering, that is what the caller sees

        async def watch(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            # The route template ("/carts/{cart_id}"), never the real path.
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            labels = (self.service, scope["method"], route)
            HTTP_REQUESTS.labels(*labels, f"{status // 100}xx").inc()
            HTTP_SECONDS.labels(*labels).observe(time.perf_counter() - started)


def instrument(app: FastAPI, service: str, engine=None) -> None:
    """Add /metrics, request metrics and, when a collector is set, traces."""
    app.add_middleware(Metrics, service=service)

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    setup_tracing(service, app=app, engine=engine)


def setup_tracing(service: str, *, app: FastAPI | None = None, engine=None):
    """Send traces to an OTLP collector (Jaeger here). Returns the provider, or None if off."""
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")
    if not endpoint:
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces"))
    )
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    if engine is not None:
        # Statements only, never their values.
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, tracer_provider=provider)
    if app is not None:
        FastAPIInstrumentor.instrument_app(
            app, tracer_provider=provider, excluded_urls="healthz,metrics"
        )
    return provider
