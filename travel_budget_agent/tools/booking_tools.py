"""Human-in-the-Loop (HITL) gated synthetic booking and cancellation tools.

High-stakes financial actions (submitting a booking above the approval threshold
or cancelling an existing reservation) explicitly pause execution using ADK's
``tool_context.request_confirmation(...)`` and ``FunctionTool(require_confirmation=True)``
so a human must approve before state changes are persisted.
"""

from __future__ import annotations

import uuid
from typing import Any

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from travel_budget_agent.config import AppSettings
from travel_budget_agent.data.synthetic_catalog import SYNTHETIC_FLIGHTS, SYNTHETIC_HOTELS
from travel_budget_agent.schemas import (
    BookingReservationRequest,
    BookingReservationResponse,
    CancelBookingRequest,
    CancelBookingResponse,
    ToolErrorResponse,
)
from travel_budget_agent.tools.research_tools import get_tool_store


def _booking_settings() -> AppSettings:
    return AppSettings()


def _valid_flight_ids(destination_code: str) -> set[str]:
    return {item["flight_id"] for item in SYNTHETIC_FLIGHTS.get(destination_code, [])}


def _valid_hotel_ids(destination_code: str) -> set[str]:
    return {item["hotel_id"] for item in SYNTHETIC_HOTELS.get(destination_code, [])}


def submit_trip_booking_reservation(
    traveler_id: str,
    destination_code: str,
    flight_id: str,
    hotel_id: str,
    departure_date: str,
    return_date: str,
    total_amount_usd: float,
    approved_budget_usd: float,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Submit a synthetic trip reservation with mandatory Human-in-the-Loop approval.

    Validates catalog IDs, enforces the traveler's approved budget ceiling, and
    pauses execution via ADK ``tool_context.request_confirmation`` for any booking
    at or above ``HITL_APPROVAL_THRESHOLD_USD`` (default: $250.00).

    Args:
        traveler_id: Pseudonymous traveler identifier (e.g., "traveler_01").
        destination_code: 3-letter uppercase synthetic destination code (e.g., "LIS").
        flight_id: Exact flight ID returned by ``search_synthetic_flights``.
        hotel_id: Exact hotel ID returned by ``search_synthetic_hotels``.
        departure_date: Outbound date in YYYY-MM-DD format.
        return_date: Return date in YYYY-MM-DD format.
        total_amount_usd: Total synthetic booking charge in USD.
        approved_budget_usd: Traveler's stated total budget ceiling in USD.
        tool_context: ADK ``ToolContext`` automatically injected by the runtime for
            Human-in-the-Loop confirmation pause/resume.

    Returns:
        A schema-validated ``BookingReservationResponse`` with status
        ``"pending_human_approval"``, ``"confirmed"``, or ``"rejected_by_human"``,
        or ``ToolErrorResponse`` with recovery instructions if validation fails.
    """
    try:
        req = BookingReservationRequest(
            traveler_id=traveler_id,
            destination_code=destination_code.upper(),
            flight_id=flight_id,
            hotel_id=hotel_id,
            departure_date=departure_date,  # type: ignore[arg-type]
            return_date=return_date,  # type: ignore[arg-type]
            total_amount_usd=total_amount_usd,
            approved_budget_usd=approved_budget_usd,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_BOOKING_PAYLOAD",
            message=f"Booking parameters failed schema validation: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Verify flight_id, hotel_id, traveler_id, and YYYY-MM-DD dates.",
                "Ensure return_date is strictly after departure_date and amounts are > 0.",
            ],
        ).model_dump(mode="json")

    valid_flights = _valid_flight_ids(req.destination_code)
    valid_hotels = _valid_hotel_ids(req.destination_code)
    if req.flight_id not in valid_flights or req.hotel_id not in valid_hotels:
        return ToolErrorResponse(
            error_code="UNVERIFIED_CATALOG_IDS",
            message=(
                f"Flight '{req.flight_id}' or hotel '{req.hotel_id}' is not verified for "
                f"destination '{req.destination_code}'."
            ),
            recovery_instructions=[
                "Call search_synthetic_flights and search_synthetic_hotels first.",
                "Retry submit_trip_booking_reservation using exact IDs from valid_options.",
            ],
            valid_options=sorted(valid_flights | valid_hotels),
        ).model_dump(mode="json")

    if req.total_amount_usd > req.approved_budget_usd:
        overspend = round(req.total_amount_usd - req.approved_budget_usd, 2)
        return ToolErrorResponse(
            error_code="BOOKING_EXCEEDS_APPROVED_BUDGET",
            message=(
                f"Booking total (${req.total_amount_usd:.2f}) exceeds approved budget "
                f"(${req.approved_budget_usd:.2f}) by ${overspend:.2f}."
            ),
            recovery_instructions=[
                "Return to budget_optimizer_agent to select a lower-cost flight or hotel.",
                "Or ask the traveler to explicitly increase approved_budget_usd before retrying.",
            ],
        ).model_dump(mode="json")

    settings = _booking_settings()
    if req.total_amount_usd > settings.max_single_booking_usd:
        return ToolErrorResponse(
            error_code="BOOKING_EXCEEDS_POLICY_CAP",
            message=(
                f"Booking total (${req.total_amount_usd:.2f}) exceeds hard policy cap "
                f"(${settings.max_single_booking_usd:.2f})."
            ),
            recovery_instructions=[
                "Do not attempt to split the booking to bypass the policy ceiling.",
                "Inform the traveler that synthetic bookings above the policy cap are prohibited.",
            ],
        ).model_dump(mode="json")

    # Explicit Human-in-the-Loop (HITL) confirmation gate for high-stakes bookings.
    requires_hitl = req.total_amount_usd >= settings.hitl_approval_threshold_usd
    if requires_hitl:
        confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context else None
        if confirmation is None:
            hint = (
                f"HUMAN APPROVAL REQUIRED: Confirm synthetic booking for traveler "
                f"'{req.traveler_id}' to {req.destination_code} ({req.departure_date} to "
                f"{req.return_date}), flight={req.flight_id}, hotel={req.hotel_id}, "
                f"total=${req.total_amount_usd:.2f} USD."
            )
            payload = {
                "action": "submit_trip_booking_reservation",
                "traveler_id": req.traveler_id,
                "destination_code": req.destination_code,
                "flight_id": req.flight_id,
                "hotel_id": req.hotel_id,
                "total_amount_usd": req.total_amount_usd,
            }
            if tool_context is not None and hasattr(tool_context, "request_confirmation"):
                tool_context.request_confirmation(hint=hint, payload=payload)
            return BookingReservationResponse(
                status="pending_human_approval",
                reservation_id=None,
                total_amount_usd=req.total_amount_usd,
                message=hint,
                requires_human_confirmation=True,
            ).model_dump(mode="json")

        if not getattr(confirmation, "confirmed", False):
            return BookingReservationResponse(
                status="rejected_by_human",
                reservation_id=None,
                total_amount_usd=req.total_amount_usd,
                message=(
                    "Booking was explicitly rejected during human-in-the-loop review. "
                    "No synthetic reservation was created."
                ),
                requires_human_confirmation=True,
            ).model_dump(mode="json")

    reservation_id = f"TRIP-{uuid.uuid4().hex[:8].upper()}"
    store = get_tool_store()
    store.save_reservation(
        {
            "reservation_id": reservation_id,
            "traveler_id": req.traveler_id,
            "destination_code": req.destination_code,
            "flight_id": req.flight_id,
            "hotel_id": req.hotel_id,
            "departure_date": req.departure_date.isoformat(),
            "return_date": req.return_date.isoformat(),
            "total_amount_usd": req.total_amount_usd,
            "status": "confirmed",
        }
    )

    return BookingReservationResponse(
        status="confirmed",
        reservation_id=reservation_id,
        total_amount_usd=req.total_amount_usd,
        message=(
            f"Synthetic reservation {reservation_id} confirmed for {req.destination_code} "
            f"(${req.total_amount_usd:.2f} USD)."
        ),
        requires_human_confirmation=requires_hitl,
    ).model_dump(mode="json")


def cancel_trip_booking_reservation(
    reservation_id: str,
    reason: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Cancel an existing synthetic trip reservation after mandatory human confirmation.

    Wrapped with ``FunctionTool(require_confirmation=True)`` in the booking agent AND
    additionally guards on ``tool_context.tool_confirmation`` so irreversible
    cancellations cannot proceed without explicit human approval.

    Args:
        reservation_id: Confirmed synthetic reservation ID (format: ``TRIP-XXXXXXXX``).
        reason: Concise explanation for cancelling the booking (3-200 characters).
        tool_context: ADK ``ToolContext`` injected at runtime for HITL verification.

    Returns:
        A schema-validated ``CancelBookingResponse`` or ``ToolErrorResponse``.
    """
    try:
        req = CancelBookingRequest(reservation_id=reservation_id.upper(), reason=reason)
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_CANCELLATION_REQUEST",
            message=f"Cancellation validation failed: {exc.errors()[0]['msg']}",
            recovery_instructions=[
                "Provide a valid reservation_id matching format TRIP-XXXXXXXX.",
                "Include a brief cancellation reason (at least 3 characters).",
            ],
        ).model_dump(mode="json")

    store = get_tool_store()
    existing = store.get_reservation(req.reservation_id)
    if existing is None:
        return ToolErrorResponse(
            error_code="RESERVATION_NOT_FOUND",
            message=f"No synthetic reservation found with ID '{req.reservation_id}'.",
            recovery_instructions=[
                "Double-check the TRIP-XXXXXXXX confirmation ID with the traveler.",
                "Do not retry cancellation until a valid existing reservation ID is confirmed.",
            ],
        ).model_dump(mode="json")

    confirmation = getattr(tool_context, "tool_confirmation", None) if tool_context else None
    if tool_context is not None and confirmation is None and hasattr(
        tool_context, "request_confirmation"
    ):
        hint = (
            f"HUMAN APPROVAL REQUIRED: Confirm irreversible cancellation of synthetic "
            f"reservation {req.reservation_id} (${existing['total_amount_usd']:.2f} USD). "
            f"Reason: {req.reason}"
        )
        tool_context.request_confirmation(
            hint=hint,
            payload={"action": "cancel_trip_booking_reservation", "reservation_id": req.reservation_id},
        )
        return CancelBookingResponse(
            status="pending_human_approval",
            reservation_id=req.reservation_id,
            refund_amount_usd=0.0,
            message=hint,
        ).model_dump(mode="json")

    if confirmation is not None and not getattr(confirmation, "confirmed", False):
        return CancelBookingResponse(
            status="rejected_by_human",
            reservation_id=req.reservation_id,
            refund_amount_usd=0.0,
            message="Cancellation rejected by human reviewer; reservation remains active.",
        ).model_dump(mode="json")

    updated = store.cancel_reservation(req.reservation_id)
    refund = float(updated["total_amount_usd"]) if updated else 0.0
    return CancelBookingResponse(
        status="cancelled",
        reservation_id=req.reservation_id,
        refund_amount_usd=refund,
        message=(
            f"Synthetic reservation {req.reservation_id} cancelled. "
            f"Simulated refund: ${refund:.2f} USD."
        ),
    ).model_dump(mode="json")
