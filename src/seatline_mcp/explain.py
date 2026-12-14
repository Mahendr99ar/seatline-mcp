"""Plain-language meaning of each booking status.

This is the domain knowledge a support agent needs and a bare status code does not
carry. It is written from the booking saga in Seatline (src/bookings/saga.ts), not
guessed: for each status it says what happened to the seats and what the customer can do.
"""
from __future__ import annotations

# status -> (meaning, next step)
STATUS_GUIDE: dict[str, tuple[str, str | None]] = {
    "NEW": (
        "The booking was just started and the seats are not held yet.",
        "Check again in a moment. It moves on by itself to held or rejected.",
    ),
    "HELD": (
        "The seats are held for the customer but not paid for yet.",
        "Pay before the hold runs out, otherwise the seats are released.",
    ),
    "PAYING": (
        "Payment was taken and the seats are being confirmed.",
        "Nothing to do. A background reconciler finishes it automatically and the card is charged once. "
        "If it stays here for a long time, escalate to support.",
    ),
    "CONFIRMED": (
        "The booking is paid and ticketed.",
        None,
    ),
    "EXPIRED": (
        "The hold ran out before payment, so the seats went back on sale.",
        "Search again and make a new booking.",
    ),
    "PAYMENT_FAILED": (
        "The card was declined. The seats were released.",
        "Try again with another card by making a new booking.",
    ),
    "FAILED": (
        "Payment went through but the seats could no longer be confirmed, so the booking failed.",
        "Make a new booking if the customer still wants to fly.",
    ),
    "CANCELLED": (
        "The customer cancelled a confirmed booking.",
        None,
    ),
    "CANCELLED_BY_AIRLINE": (
        "The airline cancelled the flight.",
        "Search for another flight if the customer still needs to travel.",
    ),
    "REJECTED": (
        "The seats were already taken when the booking started.",
        "Pick different seats.",
    ),
}

UNKNOWN = (
    "Seatline returned a status this server does not know.",
    "Escalate to support with the booking id.",
    "Unknown.",
)


def guide(status: str) -> tuple[str, str | None]:
    return STATUS_GUIDE.get(status, UNKNOWN)


def money(payment_id: str | None, refund_id: str | None) -> str:
    """Read the money state from the booking itself, so it cannot drift from the status text."""
    if refund_id:
        return "Refunded in full."
    if payment_id:
        return "Charged."
    return "Not charged."
