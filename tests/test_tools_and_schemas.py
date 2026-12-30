"""Tests for Tool & Interface Design: docstrings, descriptive names, JSON schemas, guided errors."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from travel_budget_agent.memory.session_store import PersistentTravelStore
from travel_budget_agent.schemas import (
    FlightSearchRequest,
    export_all_tool_json_schemas,
)
from travel_budget_agent.tools.booking_tools import (
    cancel_trip_booking_reservation,
    submit_trip_booking_reservation,
)
from travel_budget_agent.tools.budget_tools import (
    calculate_trip_budget_breakdown,
    retrieve_traveler_preferences,
    save_traveler_preference,
)
from travel_budget_agent.tools.research_tools import (
    configure_tool_store,
    search_destination_travel_guides,
    search_synthetic_flights,
    search_synthetic_hotels,
)


@pytest.fixture()
def memory_store() -> PersistentTravelStore:
    store = PersistentTravelStore(db_path=":memory:")
    configure_tool_store(store)
    yield store
    store.close()


def test_all_tools_have_comprehensive_docstrings_and_descriptive_names() -> None:
    tools = [
        search_synthetic_flights,
        search_synthetic_hotels,
        search_destination_travel_guides,
        calculate_trip_budget_breakdown,
        retrieve_traveler_preferences,
        save_traveler_preference,
        submit_trip_booking_reservation,
        cancel_trip_booking_reservation,
    ]
    for fn in tools:
        assert "_" in fn.__name__, f"Tool name '{fn.__name__}' should use descriptive verb_noun."
        doc = fn.__doc__ or ""
        assert len(doc) >= 150, f"Tool '{fn.__name__}' needs a comprehensive docstring."
        assert "Args:" in doc and "Returns:" in doc


def test_explicit_json_schemas_enforce_strict_validation() -> None:
    schemas = export_all_tool_json_schemas()
    assert len(schemas) >= 14
    for name, schema in schemas.items():
        assert schema.get("additionalProperties") is False, (
            f"Schema '{name}' must forbid unexpected properties."
        )

    with pytest.raises(ValidationError):
        FlightSearchRequest(
            origin_airport="JFK",
            destination_code="LIS",
            departure_date="2027-05-10",  # type: ignore[arg-type]
            return_date="2027-05-14",  # type: ignore[arg-type]
            unexpected_extra_field="blocked",  # type: ignore[call-arg]
        )


def test_flight_search_returns_schema_valid_options_and_guided_errors() -> None:
    ok = search_synthetic_flights(
        origin_airport="JFK",
        destination_code="LIS",
        departure_date="2027-05-10",
        return_date="2027-05-14",
        travelers=1,
        cabin_class="economy",
    )
    assert ok["status"] == "ok"
    assert ok["trip_nights"] == 4
    assert ok["cheapest_total_usd"] == 495.0

    # Reversed dates return guided error instead of raising an exception.
    bad_dates = search_synthetic_flights(
        origin_airport="JFK",
        destination_code="LIS",
        departure_date="2027-05-14",
        return_date="2027-05-10",
    )
    assert bad_dates["status"] == "error"
    assert bad_dates["error_code"] == "INVALID_FLIGHT_SEARCH_PARAMS"
    assert len(bad_dates["recovery_instructions"]) >= 1

    # Unsupported destination returns valid_options so the LLM can recover cleanly.
    bad_dest = search_synthetic_flights(
        origin_airport="JFK",
        destination_code="ZZZ",
        departure_date="2027-05-10",
        return_date="2027-05-14",
    )
    assert bad_dest["status"] == "error"
    assert bad_dest["error_code"] == "UNSUPPORTED_DESTINATION"
    assert any("LIS" in opt for opt in bad_dest["valid_options"])

    # Over-tight budget cap returns lowest available price hint.
    tight_budget = search_synthetic_flights(
        origin_airport="JFK",
        destination_code="LIS",
        departure_date="2027-05-10",
        return_date="2027-05-14",
        max_flight_budget_usd=100.0,
    )
    assert tight_budget["status"] == "error"
    assert tight_budget["error_code"] == "NO_FLIGHTS_WITHIN_BUDGET"
    assert any("495.00" in step for step in tight_budget["recovery_instructions"])


def test_hotel_and_guide_search_and_budget_math(memory_store: PersistentTravelStore) -> None:
    hotels = search_synthetic_hotels(destination_code="LIS", nights=4, rooms=1)
    assert hotels["status"] == "ok"
    assert hotels["matching_hotels"][0]["hotel_id"] == "HT-LIS-02"
    assert hotels["matching_hotels"][0]["total_stay_usd"] == 420.0

    guides = search_destination_travel_guides(
        query="Lisbon metro tram pass and budget lunch",
        destination_code="LIS",
    )
    assert guides["status"] == "ok"
    assert guides["backend"] == "sqlite_knowledge_store"
    assert guides["snippets"][0]["destination_code"] == "LIS"

    breakdown = calculate_trip_budget_breakdown(
        destination_code="LIS",
        nights=4,
        travelers=1,
        total_budget_usd=1800.0,
        flight_total_usd=495.0,
        hotel_total_usd=420.0,
        daily_food_per_person_usd=48.0,
        daily_activities_per_person_usd=35.0,
        daily_transit_per_person_usd=10.0,
        contingency_pct=10.0,
    )
    assert breakdown["status"] == "ok"
    assert breakdown["within_budget"] is True
    assert breakdown["estimated_total_usd"] == 1518.0
    assert breakdown["remaining_buffer_usd"] == 282.0


def test_budget_breakdown_flags_overspend_with_recommendations() -> None:
    over = calculate_trip_budget_breakdown(
        destination_code="TYO",
        nights=5,
        travelers=2,
        total_budget_usd=2000.0,
        flight_total_usd=1960.0,
        hotel_total_usd=1050.0,
    )
    assert over["status"] == "ok"
    assert over["within_budget"] is False
    assert over["overspend_usd"] > 0
    assert len(over["optimization_recommendations"]) >= 2


def test_preference_tools_block_pii_and_persist_clean_values(
    memory_store: PersistentTravelStore,
) -> None:
    blocked = save_traveler_preference(
        traveler_id="traveler_99",
        preference_key="home_airport",
        preference_value="alice@example.com",
    )
    assert blocked["status"] == "error"
    assert blocked["error_code"] == "PII_STORAGE_BLOCKED"

    saved = save_traveler_preference(
        traveler_id="traveler_99",
        preference_key="home_airport",
        preference_value="JFK",
    )
    assert saved["status"] == "ok"
    assert saved["preferences"]["home_airport"] == "JFK"

    fetched = retrieve_traveler_preferences("traveler_99")
    assert fetched["status"] == "ok"
    assert fetched["preferences"]["home_airport"] == "JFK"
