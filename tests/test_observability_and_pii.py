"""Tests for Observability & Tracing: JSON logs, intent vs outcome, OTel spans, PII redaction."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.observability.structured_logger import get_structured_logger
from travel_budget_agent.observability.tracing import configure_tracing
from travel_budget_agent.plugins.observability_plugin import ObservabilityAndTracingPlugin


def test_pii_redactor_scrubs_all_sensitive_patterns_locally() -> None:
    redactor = PiiRedactor(enable_cloud_dlp=False)
    sample = (
        "Email alex.smith@example.com, phone +1 415-555-0142, "
        "passport: P98765432, SSN 123-45-6789, card 4111-1111-1111-1111."
    )
    result = redactor.redact_text(sample)
    assert result.backend == "local_regex"
    assert result.redaction_count >= 5
    for secret in ("alex.smith@example.com", "415-555-0142", "P98765432", "123-45-6789", "4111-1111-1111-1111"):
        assert secret not in result.redacted_text
    assert "[REDACTED_EMAIL_ADDRESS]" in result.redacted_text
    assert "[REDACTED_CREDIT_CARD_NUMBER]" in result.redacted_text


def test_pii_redactor_delegates_to_google_cloud_dlp_when_enabled() -> None:
    mock_dlp_response = SimpleNamespace(
        item=SimpleNamespace(value="Contact [EMAIL_ADDRESS] for itinerary."),
        overview=SimpleNamespace(
            transformation_summaries=[
                SimpleNamespace(
                    info_type=SimpleNamespace(name="EMAIL_ADDRESS"),
                    results=[SimpleNamespace(count=1)],
                )
            ]
        ),
    )
    mock_dlp_client = SimpleNamespace(deidentify_content=lambda request: mock_dlp_response)
    redactor = PiiRedactor(
        gcp_project_id="demo-project",
        enable_cloud_dlp=True,
        dlp_client=mock_dlp_client,
    )
    result = redactor.redact_text("Contact bob@example.com for itinerary.")
    assert result.backend == "google_cloud_dlp"
    assert "bob@example.com" not in result.redacted_text
    assert "EMAIL_ADDRESS" in result.detected_types


@pytest.mark.asyncio
async def test_observability_plugin_emits_intent_outcome_json_logs_and_linked_otel_spans() -> None:
    exporter = configure_tracing(
        service_name="tripledger-test",
        in_memory_export=True,
        force_reconfigure=True,
    )
    stream = io.StringIO()
    redactor = PiiRedactor()
    logger = get_structured_logger(
        "travel_budget_agent.test_obs",
        level="INFO",
        redactor=redactor,
        stream=stream,
    )
    plugin = ObservabilityAndTracingPlugin(redactor=redactor, logger=logger)

    inv_ctx = SimpleNamespace(invocation_id="inv-trace-1", session=SimpleNamespace(id="sess-42"))
    tool = SimpleNamespace(name="search_synthetic_flights")
    tool_ctx = SimpleNamespace(agent_name="travel_research_agent", _invocation_context=inv_ctx)

    await plugin.before_run_callback(invocation_context=inv_ctx)  # type: ignore[arg-type]
    await plugin.before_tool_callback(
        tool=tool,  # type: ignore[arg-type]
        tool_args={"origin_airport": "JFK", "note": "send to leaked@example.com"},
        tool_context=tool_ctx,  # type: ignore[arg-type]
    )
    await plugin.after_tool_callback(
        tool=tool,  # type: ignore[arg-type]
        tool_args={"origin_airport": "JFK"},
        tool_context=tool_ctx,  # type: ignore[arg-type]
        result={"status": "ok", "cheapest_total_usd": 495.0},
    )
    await plugin.after_run_callback(invocation_context=inv_ctx)  # type: ignore[arg-type]

    log_lines = [json.loads(line) for line in stream.getvalue().strip().splitlines()]
    assert len(log_lines) == 2

    intent_log, outcome_log = log_lines[0], log_lines[1]
    assert intent_log["event_type"] == "agent_intent"
    assert outcome_log["event_type"] == "agent_outcome"
    assert intent_log["correlation_id"] == outcome_log["correlation_id"]
    assert outcome_log["metadata"]["intent_matched"] is True
    assert "leaked@example.com" not in json.dumps(intent_log)
    assert "[REDACTED_EMAIL_ADDRESS]" in json.dumps(intent_log)

    if exporter is not None:
        spans = exporter.get_finished_spans()
        span_names = {span.name for span in spans}
        assert "tripledger.invocation" in span_names
        assert "tripledger.tool.search_synthetic_flights" in span_names

        by_name = {span.name: span for span in spans}
        root_span = by_name["tripledger.invocation"]
        tool_span = by_name["tripledger.tool.search_synthetic_flights"]
        assert tool_span.context.trace_id == root_span.context.trace_id
        assert tool_span.parent is not None
        assert tool_span.parent.span_id == root_span.context.span_id
        assert intent_log["trace_id"] == f"{root_span.context.trace_id:032x}"
