"""Strict Pydantic v2 JSON input/output schemas for TripLedger tools and agents.

Every tool validates incoming arguments against an explicit input model
(``extra="forbid"``) and serializes structured responses via an explicit output
model so the LLM receives deterministic, schema-constrained JSON contracts.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictSchema(BaseModel):
    """Base model forbidding unexpected fields and trimming stray whitespace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Guided Error Contract (returned to the LLM with concrete recovery guidance)
# ---------------------------------------------------------------------------


class ToolErrorResponse(StrictSchema):
    """Structured error payload providing actionable recovery instructions to the LLM."""

    status: Literal["error"] = "error"
    error_code: str = Field(
        description="Machine-readable error identifier (e.g., INVALID_DATE_RANGE)."
    )
    message: str = Field(description="Clear human- and LLM-readable summary of what failed.")
    recovery_instructions: list[str] = Field(
        min_length=1,
        description="Ordered, concrete steps the agent should follow to recover gracefully.",
    )
    valid_options: list[str] = Field(
        default_factory=list,
        description="Optional list of valid parameter values the agent can retry with.",
    )


# ---------------------------------------------------------------------------
# Tool 1: Flight Search Schemas
# ---------------------------------------------------------------------------


class FlightSearchRequest(StrictSchema):
    """Validated input schema for ``search_synthetic_flights``."""

    origin_airport: str = Field(
        pattern=r"^[A-Z]{3}$",
        description="3-letter uppercase IATA departure airport code (e.g., 'JFK', 'EZE', 'MAD').",
    )
    destination_code: str = Field(
        pattern=r"^[A-Z]{3}$",
        description="3-letter uppercase synthetic destination airport code (e.g., 'LIS', 'TYO').",
    )
    departure_date: date = Field(description="Outbound flight date in YYYY-MM-DD format.")
    return_date: date = Field(description="Return flight date in YYYY-MM-DD format.")
    travelers: int = Field(default=1, ge=1, le=9, description="Total number of travelers (1-9).")
    max_flight_budget_usd: float | None = Field(
        default=None,
        gt=0,
        le=25000.0,
        description="Optional maximum total flight budget in USD across all travelers.",
    )
    cabin_class: Literal["economy", "premium_economy", "business"] = Field(
        default="economy",
        description="Preferred cabin class.",
    )

    @model_validator(mode="after")
    def validate_trip_dates(self) -> FlightSearchRequest:
        if self.return_date <= self.departure_date:
            raise ValueError("return_date must be strictly after departure_date.")
        if (self.return_date - self.departure_date).days > 60:
            raise ValueError("Synthetic trips cannot exceed 60 nights.")
        return self


class FlightOption(StrictSchema):
    """Single synthetic round-trip flight itinerary."""

    flight_id: str
    airline: str
    origin_airport: str
    destination_code: str
    cabin_class: Literal["economy", "premium_economy", "business"]
    stops: int = Field(ge=0, le=2)
    duration_hours: float = Field(gt=0)
    price_per_traveler_usd: float = Field(gt=0)
    total_price_usd: float = Field(gt=0)
    refundable: bool


class FlightSearchResponse(StrictSchema):
    """Validated output schema for ``search_synthetic_flights``."""

    status: Literal["ok"] = "ok"
    destination_city: str
    trip_nights: int = Field(ge=1)
    travelers: int = Field(ge=1)
    matching_flights: list[FlightOption]
    cheapest_total_usd: float | None = None


# ---------------------------------------------------------------------------
# Tool 2: Hotel Search Schemas
# ---------------------------------------------------------------------------


class HotelSearchRequest(StrictSchema):
    """Validated input schema for ``search_synthetic_hotels``."""

    destination_code: str = Field(
        pattern=r"^[A-Z]{3}$",
        description="3-letter uppercase destination code (e.g., 'LIS', 'TYO', 'BCN').",
    )
    nights: int = Field(ge=1, le=60, description="Number of hotel nights (1-60).")
    rooms: int = Field(default=1, ge=1, le=5, description="Number of rooms needed (1-5).")
    max_nightly_rate_usd: float | None = Field(
        default=None,
        gt=0,
        le=5000.0,
        description="Optional maximum price per room per night in USD.",
    )
    min_rating: float = Field(
        default=3.5,
        ge=1.0,
        le=5.0,
        description="Minimum synthetic guest review score (1.0 to 5.0).",
    )


class HotelOption(StrictSchema):
    """Single synthetic hotel listing."""

    hotel_id: str
    name: str
    neighborhood: str
    rating: float = Field(ge=1.0, le=5.0)
    nightly_rate_usd: float = Field(gt=0)
    total_stay_usd: float = Field(gt=0)
    free_cancellation: bool
    amenities: list[str]


class HotelSearchResponse(StrictSchema):
    """Validated output schema for ``search_synthetic_hotels``."""

    status: Literal["ok"] = "ok"
    destination_city: str
    nights: int
    rooms: int
    matching_hotels: list[HotelOption]


# ---------------------------------------------------------------------------
# Tool 3: Destination Guide / Knowledge Retrieval Schemas
# ---------------------------------------------------------------------------


class DestinationGuideRequest(StrictSchema):
    """Validated input schema for ``search_destination_travel_guides``."""

    query: str = Field(
        min_length=2,
        max_length=200,
        description="Natural-language query for destination tips, food budgets, or transit advice.",
    )
    destination_code: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{3}$",
        description="Optional 3-letter destination filter (e.g., 'LIS', 'TYO').",
    )
    top_k: int = Field(default=3, ge=1, le=10, description="Maximum number of guide snippets.")


class GuideSnippet(StrictSchema):
    """Single retrieved destination knowledge snippet."""

    doc_id: str
    destination_code: str
    title: str
    summary: str
    daily_food_estimate_usd: float
    daily_transit_estimate_usd: float
    relevance_score: float = Field(ge=0.0, le=1.0)


class DestinationGuideResponse(StrictSchema):
    """Validated output schema for ``search_destination_travel_guides``."""

    status: Literal["ok"] = "ok"
    backend: Literal["vertex_ai_search", "sqlite_knowledge_store"]
    snippets: list[GuideSnippet]


# ---------------------------------------------------------------------------
# Tool 4: Budget Optimization & Breakdown Schemas
# ---------------------------------------------------------------------------


class BudgetBreakdownRequest(StrictSchema):
    """Validated input schema for ``calculate_trip_budget_breakdown``."""

    destination_code: str = Field(pattern=r"^[A-Z]{3}$")
    nights: int = Field(ge=1, le=60)
    travelers: int = Field(ge=1, le=9)
    total_budget_usd: float = Field(gt=0, le=50000.0)
    flight_total_usd: float = Field(ge=0, le=50000.0)
    hotel_total_usd: float = Field(ge=0, le=50000.0)
    daily_food_per_person_usd: float = Field(default=55.0, ge=10.0, le=500.0)
    daily_activities_per_person_usd: float = Field(default=35.0, ge=0.0, le=500.0)
    daily_transit_per_person_usd: float = Field(default=15.0, ge=0.0, le=200.0)
    contingency_pct: float = Field(
        default=10.0,
        ge=0.0,
        le=30.0,
        description="Emergency buffer percentage added on top of trip costs.",
    )


class BudgetCategoryItem(StrictSchema):
    """Single line item in the trip budget table."""

    category: str
    amount_usd: float = Field(ge=0)
    share_of_total_pct: float = Field(ge=0, le=100.0)


class BudgetBreakdownResponse(StrictSchema):
    """Validated output schema for ``calculate_trip_budget_breakdown``."""

    status: Literal["ok"] = "ok"
    within_budget: bool
    total_budget_usd: float
    estimated_total_usd: float
    remaining_buffer_usd: float
    overspend_usd: float
    cost_per_traveler_per_day_usd: float
    line_items: list[BudgetCategoryItem]
    optimization_recommendations: list[str]


# ---------------------------------------------------------------------------
# Tool 5 & 6: Persistent Traveler Preference Schemas
# ---------------------------------------------------------------------------


class SavePreferenceRequest(StrictSchema):
    """Validated input schema for ``save_traveler_preference``."""

    traveler_id: str = Field(
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="Synthetic pseudonymous traveler identifier (never an email or SSN).",
    )
    preference_key: Literal[
        "preferred_cabin",
        "max_stops",
        "dietary_preference",
        "lodging_style",
        "budget_priority",
        "home_airport",
    ]
    preference_value: str = Field(min_length=1, max_length=120)


class PreferenceResponse(StrictSchema):
    """Validated output schema for traveler preference retrieval and persistence."""

    status: Literal["ok"] = "ok"
    traveler_id: str
    preferences: dict[str, str]


# ---------------------------------------------------------------------------
# Tool 7 & 8: Human-in-the-Loop Booking Schemas
# ---------------------------------------------------------------------------


class BookingReservationRequest(StrictSchema):
    """Validated input schema for ``submit_trip_booking_reservation``."""

    traveler_id: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    destination_code: str = Field(pattern=r"^[A-Z]{3}$")
    flight_id: str = Field(min_length=3, max_length=32)
    hotel_id: str = Field(min_length=3, max_length=32)
    departure_date: date
    return_date: date
    total_amount_usd: float = Field(gt=0, le=50000.0)
    approved_budget_usd: float = Field(gt=0, le=50000.0)

    @model_validator(mode="after")
    def validate_dates(self) -> BookingReservationRequest:
        if self.return_date <= self.departure_date:
            raise ValueError("return_date must be strictly after departure_date.")
        return self


class BookingReservationResponse(StrictSchema):
    """Validated output schema for ``submit_trip_booking_reservation``."""

    status: Literal["confirmed", "pending_human_approval", "rejected_by_human"]
    reservation_id: str | None = None
    total_amount_usd: float
    message: str
    requires_human_confirmation: bool = False


class CancelBookingRequest(StrictSchema):
    """Validated input schema for ``cancel_trip_booking_reservation``."""

    reservation_id: str = Field(
        pattern=r"^TRIP-[A-Z0-9]{6,12}$",
        description="Synthetic reservation confirmation ID (format: TRIP-XXXXXXXX).",
    )
    reason: str = Field(min_length=3, max_length=200)


class CancelBookingResponse(StrictSchema):
    """Validated output schema for ``cancel_trip_booking_reservation``."""

    status: Literal["cancelled", "pending_human_approval", "rejected_by_human"]
    reservation_id: str
    refund_amount_usd: float
    message: str


# ---------------------------------------------------------------------------
# Structured Agent Output & Self-Evaluation Schemas
# ---------------------------------------------------------------------------


class SelfEvaluationVerdict(StrictSchema):
    """Output of the self-evaluation policy guardrail in ``after_model_callback``."""

    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    checks_passed: list[str]
    violations: list[str] = Field(default_factory=list)


def export_all_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Return strict JSON Schemas (Draft 2020-12) for all tool input & output contracts."""
    models: dict[str, type[BaseModel]] = {
        "search_synthetic_flights.input": FlightSearchRequest,
        "search_synthetic_flights.output": FlightSearchResponse,
        "search_synthetic_hotels.input": HotelSearchRequest,
        "search_synthetic_hotels.output": HotelSearchResponse,
        "search_destination_travel_guides.input": DestinationGuideRequest,
        "search_destination_travel_guides.output": DestinationGuideResponse,
        "calculate_trip_budget_breakdown.input": BudgetBreakdownRequest,
        "calculate_trip_budget_breakdown.output": BudgetBreakdownResponse,
        "save_traveler_preference.input": SavePreferenceRequest,
        "save_traveler_preference.output": PreferenceResponse,
        "submit_trip_booking_reservation.input": BookingReservationRequest,
        "submit_trip_booking_reservation.output": BookingReservationResponse,
        "cancel_trip_booking_reservation.input": CancelBookingRequest,
        "cancel_trip_booking_reservation.output": CancelBookingResponse,
        "tool_error": ToolErrorResponse,
    }
    return {name: model.model_json_schema() for name, model in models.items()}
