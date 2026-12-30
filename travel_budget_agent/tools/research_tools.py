"""Synthetic travel research tools with strict JSON schemas and guided error recovery.

Every tool validates inputs via Pydantic v2 models, queries either the synthetic
travel catalog or the persistent travel knowledge store (Vertex AI Search or
SQLite vector index), and returns actionable ``ToolErrorResponse`` recovery
instructions instead of raising unhandled exceptions.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from travel_budget_agent.data.synthetic_catalog import (
    CABIN_PRICE_MULTIPLIER,
    SUPPORTED_DESTINATIONS,
    SYNTHETIC_FLIGHTS,
    SYNTHETIC_HOTELS,
)
from travel_budget_agent.memory.session_store import PersistentTravelStore
from travel_budget_agent.schemas import (
    DestinationGuideRequest,
    DestinationGuideResponse,
    FlightOption,
    FlightSearchRequest,
    FlightSearchResponse,
    GuideSnippet,
    HotelOption,
    HotelSearchRequest,
    HotelSearchResponse,
    ToolErrorResponse,
)

_TOOL_STORE: PersistentTravelStore | None = None


def configure_tool_store(store: PersistentTravelStore) -> None:
    """Bind a ``PersistentTravelStore`` instance for tool execution and testing."""
    global _TOOL_STORE
    _TOOL_STORE = store


def get_tool_store() -> PersistentTravelStore:
    """Return the active persistent store, lazily initializing a local SQLite store."""
    global _TOOL_STORE
    if _TOOL_STORE is None:
        _TOOL_STORE = PersistentTravelStore()
    return _TOOL_STORE


def _supported_codes() -> list[str]:
    return sorted(SUPPORTED_DESTINATIONS.keys())


def search_synthetic_flights(
    origin_airport: str,
    destination_code: str,
    departure_date: str,
    return_date: str,
    travelers: int = 1,
    max_flight_budget_usd: float | None = None,
    cabin_class: str = "economy",
) -> dict[str, Any]:
    """Search TripLedger's synthetic round-trip flight catalog for a destination.

    Use this tool during the research phase to retrieve verified synthetic flight
    options, carrier names, stop counts, and exact round-trip pricing scaled by
    cabin class and traveler count.

    Args:
        origin_airport: 3-letter uppercase IATA departure airport code (e.g., "JFK", "EZE").
        destination_code: 3-letter uppercase destination airport code from the supported
            synthetic catalog (LIS, TYO, MEX, BCN, BUE, REK).
        departure_date: Outbound travel date in ISO 8601 format (YYYY-MM-DD).
        return_date: Return travel date in ISO 8601 format (YYYY-MM-DD), strictly after
            ``departure_date`` and at most 60 nights later.
        travelers: Number of passengers between 1 and 9 (default: 1).
        max_flight_budget_usd: Optional ceiling in USD for total flight spend across all
            travelers. Omit or raise if no flights match.
        cabin_class: Preferred cabin tier: "economy", "premium_economy", or "business".

    Returns:
        A schema-validated JSON dict matching ``FlightSearchResponse`` on success, or
        ``ToolErrorResponse`` with ``recovery_instructions`` and ``valid_options`` when
        inputs are invalid, the destination is unsupported, or filters exclude all flights.
    """
    try:
        req = FlightSearchRequest(
            origin_airport=origin_airport.upper(),
            destination_code=destination_code.upper(),
            departure_date=departure_date,  # type: ignore[arg-type]
            return_date=return_date,  # type: ignore[arg-type]
            travelers=travelers,
            max_flight_budget_usd=max_flight_budget_usd,
            cabin_class=cabin_class.lower(),  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_FLIGHT_SEARCH_PARAMS",
            message=f"Flight search validation failed: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Verify origin_airport and destination_code are 3-letter uppercase IATA codes.",
                "Ensure departure_date and return_date use YYYY-MM-DD with return_date > departure_date.",
                "Use cabin_class in {'economy', 'premium_economy', 'business'} and travelers in 1..9.",
            ],
            valid_options=_supported_codes(),
        ).model_dump(mode="json")

    if req.destination_code not in SUPPORTED_DESTINATIONS:
        return ToolErrorResponse(
            error_code="UNSUPPORTED_DESTINATION",
            message=(
                f"Destination '{req.destination_code}' is not in the synthetic TripLedger catalog."
            ),
            recovery_instructions=[
                "Inform the traveler of the supported synthetic destinations listed in valid_options.",
                "Retry search_synthetic_flights using one of the supported 3-letter codes.",
            ],
            valid_options=[
                f"{code} ({meta['city']})" for code, meta in sorted(SUPPORTED_DESTINATIONS.items())
            ],
        ).model_dump(mode="json")

    multiplier = CABIN_PRICE_MULTIPLIER[req.cabin_class]
    nights = (req.return_date - req.departure_date).days
    raw_flights = SYNTHETIC_FLIGHTS.get(req.destination_code, [])

    options: list[FlightOption] = []
    all_totals: list[float] = []
    for entry in raw_flights:
        per_traveler = round(entry["base_economy_usd"] * multiplier, 2)
        total_price = round(per_traveler * req.travelers, 2)
        all_totals.append(total_price)
        if req.max_flight_budget_usd is not None and total_price > req.max_flight_budget_usd:
            continue
        options.append(
            FlightOption(
                flight_id=entry["flight_id"],
                airline=entry["airline"],
                origin_airport=req.origin_airport,
                destination_code=req.destination_code,
                cabin_class=req.cabin_class,
                stops=entry["stops"],
                duration_hours=entry["duration_hours"],
                price_per_traveler_usd=per_traveler,
                total_price_usd=total_price,
                refundable=entry["refundable"],
            )
        )

    if not options:
        lowest = min(all_totals) if all_totals else 0.0
        return ToolErrorResponse(
            error_code="NO_FLIGHTS_WITHIN_BUDGET",
            message=(
                f"No {req.cabin_class} flights to {req.destination_code} fit within "
                f"${req.max_flight_budget_usd:.2f} for {req.travelers} traveler(s)."
            ),
            recovery_instructions=[
                f"Increase max_flight_budget_usd to at least {lowest:.2f} USD or omit the filter.",
                "Switch cabin_class to 'economy' if currently searching a higher tier.",
                "Consider a lower-cost destination such as MEX or BUE.",
            ],
            valid_options=[f"cheapest_available_usd={lowest:.2f}", "cabin_class=economy"],
        ).model_dump(mode="json")

    options.sort(key=lambda item: item.total_price_usd)
    return FlightSearchResponse(
        destination_city=SUPPORTED_DESTINATIONS[req.destination_code]["city"],
        trip_nights=nights,
        travelers=req.travelers,
        matching_flights=options,
        cheapest_total_usd=options[0].total_price_usd,
    ).model_dump(mode="json")


def search_synthetic_hotels(
    destination_code: str,
    nights: int,
    rooms: int = 1,
    max_nightly_rate_usd: float | None = None,
    min_rating: float = 3.5,
) -> dict[str, Any]:
    """Search TripLedger's synthetic hotel inventory for a destination and stay length.

    Use this tool after determining the destination and number of nights to retrieve
    verified lodging options, neighborhood details, cancellation policies, and total
    stay costs across all requested rooms.

    Args:
        destination_code: 3-letter uppercase destination code (LIS, TYO, MEX, BCN, BUE, REK).
        nights: Total number of nights between 1 and 60.
        rooms: Number of hotel rooms required between 1 and 5 (default: 1).
        max_nightly_rate_usd: Optional maximum price per room per night in USD.
        min_rating: Minimum guest rating threshold between 1.0 and 5.0 (default: 3.5).

    Returns:
        A schema-validated JSON dict matching ``HotelSearchResponse`` on success, or
        ``ToolErrorResponse`` with actionable filter-relaxation guidance when no hotels
        match or parameters fail validation.
    """
    try:
        req = HotelSearchRequest(
            destination_code=destination_code.upper(),
            nights=nights,
            rooms=rooms,
            max_nightly_rate_usd=max_nightly_rate_usd,
            min_rating=min_rating,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_HOTEL_SEARCH_PARAMS",
            message=f"Hotel search validation failed: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Pass a 3-letter uppercase destination_code.",
                "Ensure nights is in 1..60, rooms is in 1..5, and min_rating is in 1.0..5.0.",
            ],
            valid_options=_supported_codes(),
        ).model_dump(mode="json")

    if req.destination_code not in SUPPORTED_DESTINATIONS:
        return ToolErrorResponse(
            error_code="UNSUPPORTED_DESTINATION",
            message=f"No synthetic hotels indexed for destination '{req.destination_code}'.",
            recovery_instructions=[
                "Choose one of the supported synthetic destinations in valid_options.",
                "Retry search_synthetic_hotels with the updated 3-letter destination code.",
            ],
            valid_options=_supported_codes(),
        ).model_dump(mode="json")

    raw_hotels = SYNTHETIC_HOTELS.get(req.destination_code, [])
    options: list[HotelOption] = []
    min_rate = min((h["nightly_rate_usd"] for h in raw_hotels), default=0.0)

    for entry in raw_hotels:
        if entry["rating"] < req.min_rating:
            continue
        if (
            req.max_nightly_rate_usd is not None
            and entry["nightly_rate_usd"] > req.max_nightly_rate_usd
        ):
            continue
        total_stay = round(entry["nightly_rate_usd"] * req.nights * req.rooms, 2)
        options.append(
            HotelOption(
                hotel_id=entry["hotel_id"],
                name=entry["name"],
                neighborhood=entry["neighborhood"],
                rating=entry["rating"],
                nightly_rate_usd=entry["nightly_rate_usd"],
                total_stay_usd=total_stay,
                free_cancellation=entry["free_cancellation"],
                amenities=list(entry["amenities"]),
            )
        )

    if not options:
        return ToolErrorResponse(
            error_code="NO_HOTELS_MATCH_CRITERIA",
            message=(
                f"No hotels in {req.destination_code} matched max_nightly_rate_usd="
                f"{req.max_nightly_rate_usd} and min_rating={req.min_rating}."
            ),
            recovery_instructions=[
                f"Raise max_nightly_rate_usd to at least {min_rate:.2f} USD or omit the cap.",
                "Lower min_rating to 4.0 to include value-oriented boutique stays.",
            ],
            valid_options=[f"lowest_nightly_rate_usd={min_rate:.2f}"],
        ).model_dump(mode="json")

    options.sort(key=lambda item: item.total_stay_usd)
    return HotelSearchResponse(
        destination_city=SUPPORTED_DESTINATIONS[req.destination_code]["city"],
        nights=req.nights,
        rooms=req.rooms,
        matching_hotels=options,
    ).model_dump(mode="json")


def search_destination_travel_guides(
    query: str,
    destination_code: str | None = None,
    top_k: int = 3,
) -> dict[str, Any]:
    """Retrieve persistent destination travel guides, local dining costs, and transit advice.

    Queries Vertex AI Search (Discovery Engine) when configured in Google Cloud, or
    TripLedger's persistent SQLite vector knowledge store locally, returning grounded
    daily food and local transit cost estimates for budget calculations.

    Args:
        query: Natural-language search query (e.g., "budget dining and transit tips in Lisbon").
        destination_code: Optional 3-letter uppercase destination code filter (e.g., "LIS").
        top_k: Maximum number of ranked guide snippets to return (1-10, default: 3).

    Returns:
        A schema-validated JSON dict matching ``DestinationGuideResponse`` containing
        the active backend name and ranked ``GuideSnippet`` entries, or
        ``ToolErrorResponse`` if validation fails.
    """
    try:
        req = DestinationGuideRequest(
            query=query,
            destination_code=destination_code.upper() if destination_code else None,
            top_k=top_k,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_GUIDE_QUERY",
            message=f"Destination guide query validation failed: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Provide a non-empty natural-language query (2-200 characters).",
                "If specifying destination_code, use a valid 3-letter uppercase IATA code.",
            ],
            valid_options=_supported_codes(),
        ).model_dump(mode="json")

    store = get_tool_store()
    backend, raw_snippets = store.search_destination_guides(
        req.query,
        destination_code=req.destination_code,
        top_k=req.top_k,
    )
    if not raw_snippets:
        return ToolErrorResponse(
            error_code="NO_GUIDES_FOUND",
            message="No travel guides matched the requested destination filter.",
            recovery_instructions=[
                "Retry search_destination_travel_guides without destination_code to search all guides.",
                "Or pick a supported synthetic destination from valid_options.",
            ],
            valid_options=_supported_codes(),
        ).model_dump(mode="json")

    snippets = [GuideSnippet(**item) for item in raw_snippets]
    return DestinationGuideResponse(
        backend=backend,  # type: ignore[arg-type]
        snippets=snippets,
    ).model_dump(mode="json")
