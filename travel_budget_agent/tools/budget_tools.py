"""Budget calculation and persistent traveler preference tools.

Enforces strict Pydantic validation, exact deterministic financial arithmetic
(so the LLM never guesses totals), and PII protection on persisted preferences.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from travel_budget_agent.observability.pii_redactor import PiiRedactor
from travel_budget_agent.schemas import (
    BudgetBreakdownRequest,
    BudgetBreakdownResponse,
    BudgetCategoryItem,
    PreferenceResponse,
    SavePreferenceRequest,
    ToolErrorResponse,
)
from travel_budget_agent.tools.research_tools import get_tool_store

_PREFERENCE_PII_CHECKER = PiiRedactor()


def calculate_trip_budget_breakdown(
    destination_code: str,
    nights: int,
    travelers: int,
    total_budget_usd: float,
    flight_total_usd: float,
    hotel_total_usd: float,
    daily_food_per_person_usd: float = 55.0,
    daily_activities_per_person_usd: float = 35.0,
    daily_transit_per_person_usd: float = 15.0,
    contingency_pct: float = 10.0,
) -> dict[str, Any]:
    """Compute an exact, itemized trip budget breakdown and optimization guidance.

    Always call this tool during budget optimization instead of performing mental
    arithmetic. Computes flights, lodging, food, activities, local transit, and a
    percentage contingency buffer, then evaluates whether the trip fits inside the
    traveler's total budget ceiling.

    Args:
        destination_code: 3-letter uppercase destination code (e.g., "LIS", "TYO").
        nights: Number of nights for the stay (1-60). Active days are computed as ``nights + 1``.
        travelers: Number of travelers (1-9).
        total_budget_usd: Traveler's hard maximum budget ceiling in USD.
        flight_total_usd: Verified total round-trip flight cost across all travelers in USD.
        hotel_total_usd: Verified total lodging cost across all nights and rooms in USD.
        daily_food_per_person_usd: Estimated daily meal spend per traveler (default: 55.0).
        daily_activities_per_person_usd: Estimated daily sightseeing/ticket spend (default: 35.0).
        daily_transit_per_person_usd: Estimated daily local transit spend (default: 15.0).
        contingency_pct: Emergency buffer percentage between 0 and 30 (default: 10.0).

    Returns:
        A schema-validated ``BudgetBreakdownResponse`` JSON dict containing exact line
        items, ``within_budget`` boolean, remaining buffer or overspend amount, and
        concrete optimization recommendations, or ``ToolErrorResponse`` on invalid inputs.
    """
    try:
        req = BudgetBreakdownRequest(
            destination_code=destination_code.upper(),
            nights=nights,
            travelers=travelers,
            total_budget_usd=total_budget_usd,
            flight_total_usd=flight_total_usd,
            hotel_total_usd=hotel_total_usd,
            daily_food_per_person_usd=daily_food_per_person_usd,
            daily_activities_per_person_usd=daily_activities_per_person_usd,
            daily_transit_per_person_usd=daily_transit_per_person_usd,
            contingency_pct=contingency_pct,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_BUDGET_PARAMETERS",
            message=f"Budget calculation inputs failed validation: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Confirm all USD values are positive numbers within valid bounds.",
                "Verify contingency_pct is between 0 and 30 and nights is between 1 and 60.",
                "Re-invoke calculate_trip_budget_breakdown with corrected numeric arguments.",
            ],
        ).model_dump(mode="json")

    trip_days = req.nights + 1
    food_total = round(req.daily_food_per_person_usd * req.travelers * trip_days, 2)
    activities_total = round(req.daily_activities_per_person_usd * req.travelers * trip_days, 2)
    transit_total = round(req.daily_transit_per_person_usd * req.travelers * trip_days, 2)

    subtotal = round(
        req.flight_total_usd
        + req.hotel_total_usd
        + food_total
        + activities_total
        + transit_total,
        2,
    )
    contingency_total = round(subtotal * (req.contingency_pct / 100.0), 2)
    estimated_total = round(subtotal + contingency_total, 2)

    raw_items = [
        ("Flights", round(req.flight_total_usd, 2)),
        ("Lodging", round(req.hotel_total_usd, 2)),
        ("Food & Dining", food_total),
        ("Activities & Museums", activities_total),
        ("Local Transit", transit_total),
        (f"Contingency ({req.contingency_pct:.0f}%)", contingency_total),
    ]
    denom = estimated_total or 1.0
    line_items = [
        BudgetCategoryItem(
            category=label,
            amount_usd=amount,
            share_of_total_pct=round((amount / denom) * 100.0, 1),
        )
        for label, amount in raw_items
    ]

    within_budget = estimated_total <= req.total_budget_usd
    remaining_buffer = round(max(0.0, req.total_budget_usd - estimated_total), 2)
    overspend = round(max(0.0, estimated_total - req.total_budget_usd), 2)
    per_person_per_day = round(estimated_total / (req.travelers * trip_days), 2)

    recommendations: list[str] = []
    if within_budget:
        recommendations.append(
            f"Plan fits within budget with ${remaining_buffer:.2f} remaining buffer."
        )
        if remaining_buffer >= 150.0:
            recommendations.append(
                "Optional: allocate part of the buffer toward a refundable fare or curated day tour."
            )
    else:
        recommendations.append(
            f"Current plan exceeds budget by ${overspend:.2f}; reduce lodging or flight costs before booking."
        )
        if req.hotel_total_usd > req.flight_total_usd:
            recommendations.append(
                "Lodging is the largest cost driver: select a lower nightly-rate hotel or trim 1 night."
            )
        else:
            recommendations.append(
                "Flights are the largest cost driver: switch to a 1-stop economy fare to save immediately."
            )
        if req.daily_activities_per_person_usd > 20.0:
            recommendations.append(
                "Swap one paid excursion for free local landmarks/markets from the destination guide."
            )

    return BudgetBreakdownResponse(
        within_budget=within_budget,
        total_budget_usd=req.total_budget_usd,
        estimated_total_usd=estimated_total,
        remaining_buffer_usd=remaining_buffer,
        overspend_usd=overspend,
        cost_per_traveler_per_day_usd=per_person_per_day,
        line_items=line_items,
        optimization_recommendations=recommendations,
    ).model_dump(mode="json")


def retrieve_traveler_preferences(traveler_id: str) -> dict[str, Any]:
    """Retrieve persistent traveler preferences across sessions from the travel database.

    Call this tool at the start of a planning conversation when a pseudonymous
    ``traveler_id`` is known so cabin class, home airport, dietary needs, and
    budget priorities carry across sessions automatically.

    Args:
        traveler_id: Pseudonymous alphanumeric traveler ID (e.g., "traveler_01").
            Never pass raw emails, phone numbers, or payment credentials.

    Returns:
        A schema-validated ``PreferenceResponse`` JSON dict containing stored
        preferences, or ``ToolErrorResponse`` if ``traveler_id`` is invalid or
        contains PII.
    """
    cleaned = traveler_id.strip()
    pii_check = _PREFERENCE_PII_CHECKER.redact_text(cleaned)
    if pii_check.redaction_count > 0 or not cleaned or "@" in cleaned:
        return ToolErrorResponse(
            error_code="PII_IN_TRAVELER_ID",
            message="traveler_id must be a pseudonymous identifier and cannot contain PII.",
            recovery_instructions=[
                "Ask for or assign a pseudonymous alphanumeric ID such as 'traveler_01'.",
                "Never pass email addresses, phone numbers, or passport numbers as traveler_id.",
            ],
        ).model_dump(mode="json")

    store = get_tool_store()
    prefs = store.get_preferences(cleaned)
    return PreferenceResponse(traveler_id=cleaned, preferences=prefs).model_dump(mode="json")


def save_traveler_preference(
    traveler_id: str,
    preference_key: str,
    preference_value: str,
) -> dict[str, Any]:
    """Persist a non-PII traveler preference to the durable SQLite preference store.

    Use this tool whenever a traveler states a recurring taste (preferred cabin,
    home airport, dietary preference, lodging style, stop tolerance, or budget
    priority) so future turns and sessions automatically recall it.

    Args:
        traveler_id: Pseudonymous alphanumeric traveler identifier (e.g., "traveler_01").
        preference_key: Allowed preference key in ``{"preferred_cabin", "max_stops",
            "dietary_preference", "lodging_style", "budget_priority", "home_airport"}``.
        preference_value: Non-sensitive preference value (1-120 chars; raw PII is rejected).

    Returns:
        A schema-validated ``PreferenceResponse`` containing the traveler's updated
        preference map, or ``ToolErrorResponse`` if validation or PII checks fail.
    """
    pii_check = _PREFERENCE_PII_CHECKER.redact_text(f"{traveler_id} {preference_value}")
    if pii_check.redaction_count > 0:
        return ToolErrorResponse(
            error_code="PII_STORAGE_BLOCKED",
            message=(
                f"Blocked storing sensitive PII ({', '.join(pii_check.detected_types)}) "
                "in persistent traveler preferences."
            ),
            recovery_instructions=[
                "Strip personal identifiers (emails, phones, cards, passport IDs) from preference_value.",
                "Store only non-sensitive travel preferences (e.g., 'economy', 'boutique', 'vegetarian').",
            ],
        ).model_dump(mode="json")

    try:
        req = SavePreferenceRequest(
            traveler_id=traveler_id,
            preference_key=preference_key,  # type: ignore[arg-type]
            preference_value=preference_value,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_PREFERENCE_INPUT",
            message=f"Preference validation failed: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Use an allowed preference_key from valid_options.",
                "Ensure traveler_id contains only letters, digits, underscores, or hyphens.",
            ],
            valid_options=[
                "preferred_cabin",
                "max_stops",
                "dietary_preference",
                "lodging_style",
                "budget_priority",
                "home_airport",
            ],
        ).model_dump(mode="json")

    store = get_tool_store()
    updated = store.save_preference(req.traveler_id, req.preference_key, req.preference_value)
    return PreferenceResponse(traveler_id=req.traveler_id, preferences=updated).model_dump(
        mode="json"
    )
