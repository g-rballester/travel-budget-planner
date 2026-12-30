"""Observability ADK plugin: OpenTelemetry tracing, structured JSON logs, and intent vs. outcome capture.

Links distributed OpenTelemetry spans across the entire invocation lifecycle
(user query -> coordinator -> sub-agent -> LLM call -> tool execution -> answer),
emits paired ``agent_intent`` (pre-execution) and ``agent_outcome`` (post-execution)
structured JSON log entries, and redacts all PII prior to logging or tracing.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.observability.structured_logger import (
    get_structured_logger,
    log_agent_intent,
    log_agent_outcome,
)
from travel_budget_agent.observability.tracing import get_tracer

try:
    from opentelemetry import trace as otel_trace
except ImportError:  # pragma: no cover
    otel_trace = None  # type: ignore[assignment]


class ObservabilityAndTracingPlugin(BasePlugin):
    """ADK ``BasePlugin`` providing distributed tracing and intent-vs-outcome logging."""

    def __init__(
        self,
        redactor: PiiRedactor,
        *,
        logger: logging.Logger | None = None,
        log_level: str = "INFO",
    ) -> None:
        super().__init__(name="tripledger_observability_and_tracing")
        self._redactor = redactor
        self._logger = logger or get_structured_logger(
            "travel_budget_agent.observability",
            level=log_level,
            redactor=redactor,
        )
        self._tracer = get_tracer("travel_budget_agent.plugin")
        self._active_run_spans: dict[str, tuple[Any, Any]] = {}
        self._active_agent_spans: dict[str, tuple[Any, Any]] = {}
        self._active_tool_state: dict[str, dict[str, Any]] = {}
        self._active_model_state: dict[str, dict[str, Any]] = {}

    def _start_attached_span(
        self, span_name: str, attributes: dict[str, Any]
    ) -> tuple[Any, Any]:
        span = self._tracer.start_span(span_name)
        for key, value in attributes.items():
            if value is not None:
                safe_val = (
                    self._redactor.redact_text(str(value)).redacted_text
                    if isinstance(value, str)
                    else value
                )
                span.set_attribute(key, safe_val)
        token = None
        if otel_trace is not None:
            ctx = otel_trace.set_span_in_context(span)
            from opentelemetry import context as otel_context

            token = otel_context.attach(ctx)
        return span, token

    def _end_attached_span(self, span_and_token: tuple[Any, Any] | None) -> None:
        if not span_and_token:
            return
        span, token = span_and_token
        try:
            span.end()
        finally:
            if token is not None:
                from opentelemetry import context as otel_context

                otel_context.detach(token)

    async def before_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> types.Content | None:
        inv_id = getattr(invocation_context, "invocation_id", str(uuid.uuid4()))
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", None)
        self._active_run_spans[inv_id] = self._start_attached_span(
            "tripledger.invocation",
            {
                "tripledger.invocation_id": inv_id,
                "tripledger.session_id": session_id,
            },
        )
        return None

    async def after_run_callback(self, *, invocation_context: InvocationContext) -> None:
        inv_id = getattr(invocation_context, "invocation_id", "")
        self._end_attached_span(self._active_run_spans.pop(inv_id, None))

    async def before_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        agent_name = getattr(agent, "name", "unknown_agent")
        model_name = str(getattr(agent, "model", "workflow_orchestrator"))
        key = f"{agent_name}:{id(callback_context)}"
        self._active_agent_spans[key] = self._start_attached_span(
            f"tripledger.agent.{agent_name}",
            {
                "gen_ai.agent.name": agent_name,
                "gen_ai.request.model": model_name,
            },
        )
        return None

    async def after_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        agent_name = getattr(agent, "name", "unknown_agent")
        key = f"{agent_name}:{id(callback_context)}"
        self._end_attached_span(self._active_agent_spans.pop(key, None))
        return None

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        model_name = str(getattr(llm_request, "model", "gemini"))
        correlation_id = f"llm-{uuid.uuid4().hex[:10]}"
        session_id = getattr(
            getattr(getattr(callback_context, "_invocation_context", None), "session", None),
            "id",
            None,
        )
        span_token = self._start_attached_span(
            f"tripledger.llm.{agent_name}",
            {
                "gen_ai.request.model": model_name,
                "tripledger.correlation_id": correlation_id,
            },
        )
        self._active_model_state[str(id(callback_context))] = {
            "correlation_id": correlation_id,
            "start_time": time.perf_counter(),
            "model_name": model_name,
            "session_id": session_id,
            "span_token": span_token,
        }
        log_agent_intent(
            self._logger,
            agent_name=agent_name,
            session_id=session_id,
            correlation_id=correlation_id,
            intended_action="invoke_llm_reasoning",
            target_name=model_name,
            parameters={"message_count": len(getattr(llm_request, "contents", []) or [])},
            expected_effect="Generate grounded response or schema-valid tool call",
        )
        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        state = self._active_model_state.pop(str(id(callback_context)), None)
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        if state:
            latency_ms = (time.perf_counter() - state["start_time"]) * 1000.0
            usage = getattr(llm_response, "usage_metadata", None)
            outcome_summary = {
                "prompt_tokens": getattr(usage, "prompt_token_count", None),
                "output_tokens": getattr(usage, "candidates_token_count", None),
            }
            log_agent_outcome(
                self._logger,
                agent_name=agent_name,
                session_id=state["session_id"],
                correlation_id=state["correlation_id"],
                intended_action="invoke_llm_reasoning",
                target_name=state["model_name"],
                actual_status="ok",
                intent_matched=True,
                latency_ms=latency_ms,
                outcome_summary=outcome_summary,
            )
            self._end_attached_span(state["span_token"])
        return None

    async def on_model_error_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
        error: Exception,
    ) -> LlmResponse | None:
        state = self._active_model_state.pop(str(id(callback_context)), None)
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        if state:
            latency_ms = (time.perf_counter() - state["start_time"]) * 1000.0
            span, _ = state["span_token"]
            span.record_exception(error)
            log_agent_outcome(
                self._logger,
                agent_name=agent_name,
                session_id=state["session_id"],
                correlation_id=state["correlation_id"],
                intended_action="invoke_llm_reasoning",
                target_name=state["model_name"],
                actual_status="error",
                intent_matched=False,
                latency_ms=latency_ms,
                outcome_summary={"error_message": str(error)},
                error_type=type(error).__name__,
            )
            self._end_attached_span(state["span_token"])
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        session_id = getattr(
            getattr(getattr(tool_context, "_invocation_context", None), "session", None),
            "id",
            None,
        )
        correlation_id = f"tool-{uuid.uuid4().hex[:10]}"
        redacted_args = self._redactor.redact_payload(tool_args)

        span_token = self._start_attached_span(
            f"tripledger.tool.{tool_name}",
            {
                "tripledger.tool.name": tool_name,
                "tripledger.agent.name": agent_name,
                "tripledger.correlation_id": correlation_id,
            },
        )
        key = f"{tool_name}:{id(tool_context)}"
        self._active_tool_state[key] = {
            "correlation_id": correlation_id,
            "start_time": time.perf_counter(),
            "session_id": session_id,
            "agent_name": agent_name,
            "span_token": span_token,
        }
        log_agent_intent(
            self._logger,
            agent_name=agent_name,
            session_id=session_id,
            correlation_id=correlation_id,
            intended_action="execute_tool",
            target_name=tool_name,
            parameters=redacted_args,
            expected_effect=f"Return schema-validated response from {tool_name}",
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        key = f"{tool_name}:{id(tool_context)}"
        state = self._active_tool_state.pop(key, None)
        actual_status = str(result.get("status", "ok")) if isinstance(result, dict) else "ok"
        intent_matched = actual_status in {"ok", "confirmed", "cancelled", "pending_human_approval"}
        redacted_summary = (
            self._redactor.redact_payload(
                {
                    "status": actual_status,
                    "error_code": result.get("error_code"),
                    "reservation_id": result.get("reservation_id"),
                    "within_budget": result.get("within_budget"),
                }
            )
            if isinstance(result, dict)
            else {"result_type": type(result).__name__}
        )

        if state:
            latency_ms = (time.perf_counter() - state["start_time"]) * 1000.0
            span, _ = state["span_token"]
            span.set_attribute("tripledger.tool.status", actual_status)
            span.set_attribute("tripledger.tool.intent_matched", intent_matched)
            log_agent_outcome(
                self._logger,
                agent_name=state["agent_name"],
                session_id=state["session_id"],
                correlation_id=state["correlation_id"],
                intended_action="execute_tool",
                target_name=tool_name,
                actual_status=actual_status,
                intent_matched=intent_matched,
                latency_ms=latency_ms,
                outcome_summary=redacted_summary,
                error_type=result.get("error_code") if isinstance(result, dict) else None,
            )
            self._end_attached_span(state["span_token"])
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        key = f"{tool_name}:{id(tool_context)}"
        state = self._active_tool_state.pop(key, None)
        if state:
            latency_ms = (time.perf_counter() - state["start_time"]) * 1000.0
            span, _ = state["span_token"]
            span.record_exception(error)
            log_agent_outcome(
                self._logger,
                agent_name=state["agent_name"],
                session_id=state["session_id"],
                correlation_id=state["correlation_id"],
                intended_action="execute_tool",
                target_name=tool_name,
                actual_status="exception",
                intent_matched=False,
                latency_ms=latency_ms,
                outcome_summary={"error_message": str(error)},
                error_type=type(error).__name__,
            )
            self._end_attached_span(state["span_token"])
        return None
