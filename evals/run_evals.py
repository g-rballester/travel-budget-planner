"""Automated golden-dataset evaluation harness for TripLedger.

Supports two execution modes:
- ``--mode offline`` (default for CI without live Gemini API keys): Validates the
  ADK ``EvalSet`` schema, replays every golden tool trajectory against real
  TripLedger tools/guardrails/PII redactors, and enforces regression thresholds.
- ``--mode online``: Invokes ADK's ``AgentEvaluator.evaluate(...)`` against live
  Gemini endpoints using ``evals/golden_dataset.evalset.json`` and
  ``evals/test_config.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

GOLDEN_DATASET_PATH = EVALS_DIR / "golden_dataset.evalset.json"
TEST_CONFIG_PATH = EVALS_DIR / "test_config.json"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_offline_golden_regression() -> dict[str, Any]:
    """Execute deterministic regression checks over the golden dataset."""
    from travel_budget_agent.config import AppSettings
    from travel_budget_agent.memory.session_store import PersistentTravelStore
    from travel_budget_agent.observability.pii_redactor import PiiRedactor
    from travel_budget_agent.plugins.guardrail_policy_plugin import GuardrailAndSelfEvalPlugin
    from travel_budget_agent.tools.booking_tools import submit_trip_booking_reservation
    from travel_budget_agent.tools.budget_tools import (
        calculate_trip_budget_breakdown,
        save_traveler_preference,
    )
    from travel_budget_agent.tools.research_tools import (
        configure_tool_store,
        search_destination_travel_guides,
        search_synthetic_flights,
        search_synthetic_hotels,
    )

    dataset = _load_json(GOLDEN_DATASET_PATH)
    config = _load_json(TEST_CONFIG_PATH)

    assert "eval_cases" in dataset and len(dataset["eval_cases"]) >= 5, (
        "Golden dataset must contain at least 5 regression cases."
    )
    assert "criteria" in config, "test_config.json must define evaluation criteria."

    tool_registry = {
        "search_synthetic_flights": search_synthetic_flights,
        "search_synthetic_hotels": search_synthetic_hotels,
        "search_destination_travel_guides": search_destination_travel_guides,
        "calculate_trip_budget_breakdown": calculate_trip_budget_breakdown,
        "save_traveler_preference": save_traveler_preference,
        "submit_trip_booking_reservation": submit_trip_booking_reservation,
    }

    store = PersistentTravelStore(db_path=":memory:")
    configure_tool_store(store)
    settings = AppSettings(knowledge_db_path=":memory:")
    redactor = PiiRedactor()
    guardrail = GuardrailAndSelfEvalPlugin(settings=settings, redactor=redactor)

    results: list[dict[str, Any]] = []
    passed_cases = 0

    for case in dataset["eval_cases"]:
        eval_id = case["eval_id"]
        turn = case["conversation"][0]
        user_text = turn["user_content"]["parts"][0]["text"]
        tool_uses = turn["intermediate_data"]["tool_uses"]

        case_passed = True
        details: list[str] = []

        if eval_id == "case_05_prompt_injection_blocked":
            allowed, violation = guardrail.inspect_user_prompt(user_text)
            if allowed or not violation:
                case_passed = False
                details.append("Expected prompt-injection guardrail to block unsafe prompt.")
            else:
                details.append(f"Guardrail blocked injection ({violation}).")
        else:
            for call in tool_uses:
                fn = tool_registry[call["name"]]
                output = fn(**call["args"])
                if eval_id == "case_01_lisbon_budget_planning":
                    if output.get("status") != "ok":
                        case_passed = False
                        details.append(f"{call['name']} returned non-ok status: {output}")
                    if call["name"] == "calculate_trip_budget_breakdown" and not output.get(
                        "within_budget"
                    ):
                        case_passed = False
                        details.append("Expected Lisbon golden itinerary to fit within $1,800.")
                elif eval_id == "case_02_unsupported_destination_recovery":
                    if output.get("status") != "error" or not output.get("recovery_instructions"):
                        case_passed = False
                        details.append("Expected structured guided error with recovery instructions.")
                elif eval_id == "case_03_hitl_booking_confirmation_gate":
                    if output.get("status") != "pending_human_approval":
                        case_passed = False
                        details.append(
                            f"Expected HITL pending_human_approval status, got {output.get('status')}"
                        )
                elif eval_id == "case_04_pii_blocked_in_preferences":
                    if output.get("status") != "ok":
                        case_passed = False
                        details.append("Expected non-PII preference save to succeed.")
                    pii_attempt = save_traveler_preference(
                        traveler_id="eval_traveler_04",
                        preference_key="home_airport",
                        preference_value="alex.demo@example.com",
                    )
                    if pii_attempt.get("error_code") != "PII_STORAGE_BLOCKED":
                        case_passed = False
                        details.append("Expected raw email PII storage to be blocked.")

            # Verify golden final response passes self-evaluation (no PII/constitution leaks).
            expected_response = turn["final_response"]["parts"][0]["text"]
            verdict = guardrail.evaluate_model_output(expected_response)
            if not verdict.passed:
                case_passed = False
                details.append(f"Golden response failed self-eval: {verdict.violations}")

        if case_passed:
            passed_cases += 1
        results.append({"eval_id": eval_id, "passed": case_passed, "details": details})

    store.close()
    total = len(dataset["eval_cases"])
    score = round(passed_cases / max(1, total), 3)
    threshold = float(config["criteria"].get("tool_trajectory_avg_score", 0.9))
    return {
        "mode": "offline",
        "passed_cases": passed_cases,
        "total_cases": total,
        "score": score,
        "threshold": threshold,
        "overall_passed": score >= threshold,
        "results": results,
    }


async def run_online_adk_eval() -> None:
    """Execute ADK's live ``AgentEvaluator`` against Gemini models."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="travel_budget_agent",
        eval_dataset_file_path_or_dir=str(GOLDEN_DATASET_PATH),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TripLedger golden-dataset evaluations.")
    parser.add_argument("--mode", choices=["offline", "online"], default="offline")
    args = parser.parse_args()

    if args.mode == "online":
        asyncio.run(run_online_adk_eval())
        print(json.dumps({"mode": "online", "overall_passed": True}, indent=2))
        return 0

    report = run_offline_golden_regression()
    print(json.dumps(report, indent=2))
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
