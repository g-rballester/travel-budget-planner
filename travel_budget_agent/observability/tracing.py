"""OpenTelemetry distributed tracing setup for Google Cloud Trace and local execution.

Links end-to-end spans from user query -> root coordinator -> sub-agents ->
LLM calls -> tool executions -> final answer, and exposes the active trace/span
IDs for correlation in structured JSON logs.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator

try:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback when opentelemetry is not installed
    OTEL_AVAILABLE = False
    trace = None  # type: ignore[assignment]
    InMemorySpanExporter = None  # type: ignore[assignment]

_TRACING_CONFIGURED = False
_MEMORY_EXPORTER: Any | None = None


def configure_tracing(
    *,
    service_name: str = "tripledger-travel-budget-agent",
    gcp_project_id: str | None = None,
    enable_cloud_trace: bool = False,
    in_memory_export: bool = False,
    force_reconfigure: bool = False,
) -> Any | None:
    """Configure an OpenTelemetry ``TracerProvider`` for Cloud Trace or local export."""
    global _TRACING_CONFIGURED, _MEMORY_EXPORTER

    if not OTEL_AVAILABLE:
        return None
    if _TRACING_CONFIGURED and not force_reconfigure:
        return _MEMORY_EXPORTER

    current_provider = trace.get_tracer_provider()
    existing_sdk_provider = isinstance(current_provider, TracerProvider)

    if existing_sdk_provider:
        provider = current_provider
    else:
        resource = Resource.create(
            {
                "service.name": service_name,
                "service.namespace": "tripledger",
                "deployment.environment": os.getenv("TRIPLEDGER_ENV", "local"),
            }
        )
        provider = TracerProvider(resource=resource)

    _MEMORY_EXPORTER = None

    if in_memory_export and InMemorySpanExporter is not None:
        _MEMORY_EXPORTER = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_MEMORY_EXPORTER))
    elif not existing_sdk_provider and enable_cloud_trace and gcp_project_id:
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            cloud_exporter = CloudTraceSpanExporter(project_id=gcp_project_id)
            provider.add_span_processor(BatchSpanProcessor(cloud_exporter))
        except Exception:
            if os.getenv("OTEL_CONSOLE_EXPORT", "false").lower() == "true":
                provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif not existing_sdk_provider and os.getenv("OTEL_CONSOLE_EXPORT", "false").lower() == "true":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    if not existing_sdk_provider:
        trace.set_tracer_provider(provider)
    _TRACING_CONFIGURED = True
    return _MEMORY_EXPORTER


def get_tracer(name: str = "travel_budget_agent") -> Any:
    """Return an OpenTelemetry tracer (or a lightweight no-op tracer if unavailable)."""
    if OTEL_AVAILABLE and trace is not None:
        return trace.get_tracer(name)
    return _NoOpTracer()


def get_current_trace_context() -> tuple[str | None, str | None]:
    """Return ``(trace_id_hex, span_id_hex)`` for the currently active span."""
    if not (OTEL_AVAILABLE and trace is not None):
        return None, None
    span = trace.get_current_span()
    if span is None:
        return None, None
    ctx = span.get_span_context()
    if ctx is None or not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"


class _NoOpSpan:
    """Minimal fallback span when OpenTelemetry is absent."""

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def add_event(self, name: str, attributes: dict[str, Any] | None = None) -> None:
        return None

    def record_exception(self, exception: Exception) -> None:
        return None

    def end(self) -> None:
        return None

    def __enter__(self) -> _NoOpSpan:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _NoOpTracer:
    def start_span(self, name: str, **kwargs: Any) -> _NoOpSpan:
        return _NoOpSpan()

    @contextmanager
    def start_as_current_span(self, name: str, **kwargs: Any) -> Iterator[_NoOpSpan]:
        yield _NoOpSpan()
