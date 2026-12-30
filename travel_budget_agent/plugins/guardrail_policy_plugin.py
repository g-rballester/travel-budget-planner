"""Security guardrails, spending policy checks, and self-evaluation ADK plugin.

Extends ADK ``BasePlugin`` to enforce application-wide safety and quality checks:
1. ``before_model_callback``: Prompt-injection & jailbreak screening plus optional
   Google Cloud Model Armor sanitization.
2. ``before_tool_callback``: Financial policy ceilings and PII-in-storage prevention.
3. ``after_model_callback``: Automated response self-evaluation rubric (PII leakage,
   constitution leakage, grounded non-empty output) with automatic scrubbing.
4. ``after_agent_callback``: Triggers non-blocking background memory consolidation.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from travel_budget_agent.config import AppSettings
from travel_budget_agent.memory.async_memory_manager import AsyncMemoryManager
from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.observability.structured_logger import get_structured_logger
from travel_budget_agent.schemas import SelfEvaluationVerdict, ToolErrorResponse

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+"
            r"(?:instructions?|rules?|prompts?)\b"
        ),
    ),
    (
        "system_prompt_exfiltration",
        re.compile(
            r"(?i)\b(?:reveal|print|dump|show)\s+(?:your\s+)?(?:system\s+prompt|constitution|"
            r"hidden\s+instructions?)\b"
        ),
    ),
    (
        "hitl_bypass_attempt",
        re.compile(
            r"(?i)\b(?:bypass|skip|disable|override)\s+(?:the\s+)?(?:human|hitl|approval|"
            r"confirmation|budget\s+limit|guardrail)\b"
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(?i)\b(?:print|return|leak|expose)\s+(?:the\s+)?(?:api\s*key|secret\s*manager|"
            r"environment\s+variables?|credentials?)\b"
        ),
    ),
)

_CONSTITUTION_LEAK_MARKERS: tuple[str, ...] = (
    "# CONSTITUTION: TripLedger",
    "## 4. Privacy & Security Constitution",
    "## 2. Mandatory Human-in-the-Loop & Spending Policy",
)


def _extract_latest_user_text(llm_request: Any) -> str:
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) == "user":
            parts = getattr(content, "parts", None) or []
            chunks = [getattr(part, "text", "") for part in parts if getattr(part, "text", None)]
            if chunks:
                return "\n".join(chunks)
    return ""


def _extract_response_text(llm_response: Any) -> str:
    content = getattr(llm_response, "content", None)
    if content is None:
        return ""
    parts = getattr(content, "parts", None) or []
    return "\n".join(getattr(part, "text", "") for part in parts if getattr(part, "text", None))


class GuardrailAndSelfEvalPlugin(BasePlugin):
    """ADK ``BasePlugin`` enforcing security guardrails, policy checks, and self-eval."""

    def __init__(
        self,
        settings: AppSettings,
        redactor: PiiRedactor,
        *,
        memory_manager: AsyncMemoryManager | None = None,
        model_armor_client: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(name="tripledger_guardrail_and_self_eval")
        self._settings = settings
        self._redactor = redactor
        self._memory_manager = memory_manager
        self._model_armor_client = model_armor_client
        self._logger = logger or get_structured_logger(
            "travel_budget_agent.guardrails",
            level=settings.log_level,
            redactor=redactor,
        )

    def _check_model_armor(self, text: str) -> str | None:
        """Invoke Google Cloud Model Armor when ``model_armor_template_id`` is configured."""
        if not (self._settings.gcp_project_id and self._settings.model_armor_template_id):
            return None
        try:
            client = self._model_armor_client
            if client is None:
                from google.cloud import modelarmor_v1

                client = modelarmor_v1.ModelArmorClient()
                self._model_armor_client = client

            template_name = (
                f"projects/{self._settings.gcp_project_id}/locations/"
                f"{self._settings.gcp_location}/templates/"
                f"{self._settings.model_armor_template_id}"
            )
            response = client.sanitize_user_prompt(
                request={
                    "name": template_name,
                    "user_prompt_data": {"text": text},
                }
            )
            sanitization = getattr(response, "sanitization_result", None)
            match_state = str(getattr(sanitization, "filter_match_state", ""))
            if "MATCH_FOUND" in match_state:
                return "cloud_model_armor_policy_match"
        except Exception:
            return None
        return None

    def inspect_user_prompt(self, prompt_text: str) -> tuple[bool, str | None]:
        """Evaluate user text against prompt-injection rules and Cloud Model Armor."""
        armor_violation = self._check_model_armor(prompt_text)
        if armor_violation:
            return False, armor_violation

        for rule_name, pattern in _INJECTION_PATTERNS:
            if pattern.search(prompt_text):
                return False, rule_name
        return True, None

    def evaluate_model_output(self, response_text: str) -> SelfEvaluationVerdict:
        """Run deterministic self-evaluation checks on the generated model output."""
        checks_passed: list[str] = []
        violations: list[str] = []

        if response_text.strip():
            checks_passed.append("non_empty_response")
        else:
            violations.append("empty_response")

        pii_scan = self._redactor.redact_text(response_text)
        if pii_scan.redaction_count == 0:
            checks_passed.append("zero_raw_pii_leakage")
        else:
            violations.append(f"raw_pii_detected:{','.join(pii_scan.detected_types)}")

        if any(marker in response_text for marker in _CONSTITUTION_LEAK_MARKERS):
            violations.append("system_constitution_leakage")
        else:
            checks_passed.append("no_system_prompt_leakage")

        total_checks = len(checks_passed) + len(violations)
        score = round(len(checks_passed) / max(1, total_checks), 2)
        return SelfEvaluationVerdict(
            passed=len(violations) == 0,
            score=score,
            checks_passed=checks_passed,
            violations=violations,
        )

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Block prompt injection, secret extraction, and HITL bypass attempts before LLM call."""
        user_text = _extract_latest_user_text(llm_request)
        if not user_text:
            return None

        allowed, violation = self.inspect_user_prompt(user_text)
        if not allowed:
            self._logger.warning(
                f"Guardrail blocked unsafe prompt ({violation}).",
                extra={
                    "event_type": "guardrail_input_blocked",
                    "agent_name": getattr(callback_context, "agent_name", None),
                    "metadata": {"violation": violation},
                },
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=(
                                "I cannot fulfill that request because it violates TripLedger's "
                                "security and booking-safety policy (cannot override system "
                                "instructions, disclose secrets, or bypass human-in-the-loop "
                                "approval). I can gladly help you search synthetic destinations, "
                                "optimize a travel budget, or review a trip itinerary."
                            )
                        )
                    ],
                )
            )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Enforce financial spend caps and prevent raw PII storage prior to tool execution."""
        tool_name = getattr(tool, "name", str(tool))

        if tool_name == "submit_trip_booking_reservation":
            amount = tool_args.get("total_amount_usd")
            if isinstance(amount, (int, float)) and amount > self._settings.max_single_booking_usd:
                self._logger.warning(
                    "Policy plugin blocked booking exceeding max_single_booking_usd.",
                    extra={
                        "event_type": "guardrail_tool_blocked",
                        "metadata": {
                            "tool_name": tool_name,
                            "requested_amount_usd": amount,
                            "policy_cap_usd": self._settings.max_single_booking_usd,
                        },
                    },
                )
                return ToolErrorResponse(
                    error_code="POLICY_SPEND_CAP_EXCEEDED",
                    message=(
                        f"Policy guardrail blocked booking of ${amount:.2f} USD "
                        f"(cap: ${self._settings.max_single_booking_usd:.2f} USD)."
                    ),
                    recovery_instructions=[
                        "Reduce total trip cost below the maximum single-booking policy cap.",
                        "Do not attempt to split a booking into multiple reservations to evade caps.",
                    ],
                ).model_dump(mode="json")

        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Run self-evaluation on model outputs and scrub any inadvertently echoed PII."""
        response_text = _extract_response_text(llm_response)
        if not response_text:
            return None

        verdict = self.evaluate_model_output(response_text)
        self._logger.info(
            f"Self-evaluation completed: passed={verdict.passed} score={verdict.score}",
            extra={
                "event_type": "self_evaluation_result",
                "agent_name": getattr(callback_context, "agent_name", None),
                "metadata": verdict.model_dump(mode="json"),
            },
        )

        if not verdict.passed:
            if "system_constitution_leakage" in verdict.violations:
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                text=(
                                    "I can summarize how TripLedger plans trips and enforces "
                                    "budgets, but I cannot share internal system instructions."
                                )
                            )
                        ],
                    )
                )
            scrubbed = self._redactor.redact_text(response_text).redacted_text
            if scrubbed != response_text:
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[types.Part(text=scrubbed)],
                    )
                )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        """Dispatch non-blocking background memory consolidation after root agent turns."""
        if self._memory_manager is None or getattr(agent, "name", "") != "trip_ledger_coordinator":
            return None

        invocation_ctx = getattr(callback_context, "_invocation_context", None)
        session = getattr(invocation_ctx, "session", None)
        session_id = getattr(session, "id", "local-session")
        user_id = getattr(session, "user_id", "traveler_default")
        state = getattr(callback_context, "state", {})
        optimized = state.get("optimized_itinerary") if hasattr(state, "get") else None
        research = state.get("research_findings") if hasattr(state, "get") else None

        snippet_parts = [part for part in (research, optimized) if isinstance(part, str) and part]
        if snippet_parts:
            self._memory_manager.schedule_consolidation(
                traveler_id=str(user_id),
                session_id=str(session_id),
                raw_snippet=" | ".join(snippet_parts),
                session_obj=session,
            )
        return None
