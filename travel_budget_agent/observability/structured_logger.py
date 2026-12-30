"""Structured JSON logging with trace correlation, PII redaction, and intent/outcome helpers.

All logs emit single-line JSON payloads formatted for Google Cloud Logging
(``severity``, ``timestamp``, ``trace_id``, ``span_id``, ``event_type``, ``metadata``)
with automatic PII scrubbing prior to emission.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.observability.tracing import get_current_trace_context


class StructuredJsonFormatter(logging.Formatter):
    """Formats Python ``LogRecord`` instances into redacted Cloud Logging JSON lines."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor or PiiRedactor()

    def format(self, record: logging.LogRecord) -> str:
        trace_id, span_id = get_current_trace_context()
        raw_message = record.getMessage()
        redacted_message = self._redactor.redact_text(raw_message).redacted_text

        metadata = getattr(record, "metadata", None)
        redacted_metadata = self._redactor.redact_payload(metadata) if metadata is not None else {}

        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "event_type": getattr(record, "event_type", "application_log"),
            "message": redacted_message,
            "trace_id": getattr(record, "trace_id", None) or trace_id,
            "span_id": getattr(record, "span_id", None) or span_id,
            "agent_name": getattr(record, "agent_name", None),
            "session_id": getattr(record, "session_id", None),
            "correlation_id": getattr(record, "correlation_id", None),
            "metadata": redacted_metadata,
        }
        if record.exc_info:
            payload["exception"] = self._redactor.redact_text(
                self.formatException(record.exc_info)
            ).redacted_text
        return json.dumps(payload, default=str, ensure_ascii=True)


def get_structured_logger(
    name: str = "travel_budget_agent",
    *,
    level: str = "INFO",
    redactor: PiiRedactor | None = None,
    stream: Any | None = None,
) -> logging.Logger:
    """Return a logger configured with ``StructuredJsonFormatter`` and PII scrubbing."""
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False

    if not logger.handlers or stream is not None:
        if stream is not None:
            logger.handlers.clear()
        handler = logging.StreamHandler(stream or sys.stdout)
        handler.setFormatter(StructuredJsonFormatter(redactor=redactor))
        logger.addHandler(handler)
    return logger


def log_agent_intent(
    logger: logging.Logger,
    *,
    agent_name: str,
    session_id: str | None,
    correlation_id: str,
    intended_action: str,
    target_name: str,
    parameters: dict[str, Any],
    expected_effect: str,
) -> None:
    """Emit a structured ``agent_intent`` record immediately BEFORE executing an action."""
    logger.info(
        f"INTENT [{agent_name}] -> {intended_action} ({target_name})",
        extra={
            "event_type": "agent_intent",
            "agent_name": agent_name,
            "session_id": session_id,
            "correlation_id": correlation_id,
            "metadata": {
                "phase": "intent",
                "intended_action": intended_action,
                "target_name": target_name,
                "parameters": parameters,
                "expected_effect": expected_effect,
            },
        },
    )


def log_agent_outcome(
    logger: logging.Logger,
    *,
    agent_name: str,
    session_id: str | None,
    correlation_id: str,
    intended_action: str,
    target_name: str,
    actual_status: str,
    intent_matched: bool,
    latency_ms: float,
    outcome_summary: dict[str, Any],
    error_type: str | None = None,
) -> None:
    """Emit a structured ``agent_outcome`` record immediately AFTER action completion."""
    level = logging.INFO if actual_status in {"ok", "confirmed", "pending_human_approval"} else logging.WARNING
    logger.log(
        level,
        f"OUTCOME [{agent_name}] <- {intended_action} ({target_name}) status={actual_status}",
        extra={
            "event_type": "agent_outcome",
            "agent_name": agent_name,
            "session_id": session_id,
            "correlation_id": correlation_id,
            "metadata": {
                "phase": "outcome",
                "intended_action": intended_action,
                "target_name": target_name,
                "actual_status": actual_status,
                "intent_matched": intent_matched,
                "latency_ms": round(latency_ms, 2),
                "outcome_summary": outcome_summary,
                "error_type": error_type,
            },
        },
    )
