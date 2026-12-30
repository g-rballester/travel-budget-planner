"""Observability package: PII redaction, structured JSON logging, and OpenTelemetry tracing."""

from travel_budget_agent.observability.pii_redactor import PiiRedactor, RedactionResult
from travel_budget_agent.observability.structured_logger import (
    get_structured_logger,
    log_agent_intent,
    log_agent_outcome,
)
from travel_budget_agent.observability.tracing import (
    configure_tracing,
    get_current_trace_context,
    get_tracer,
)

__all__ = [
    "PiiRedactor",
    "RedactionResult",
    "configure_tracing",
    "get_current_trace_context",
    "get_structured_logger",
    "get_tracer",
    "log_agent_intent",
    "log_agent_outcome",
]
