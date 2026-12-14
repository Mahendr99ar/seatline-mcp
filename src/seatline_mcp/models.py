"""What the tools return. Every field is typed, so the agent gets a schema, not free text."""
from __future__ import annotations

from pydantic import BaseModel, Field


class Airport(BaseModel):
    code: str
    city: str
    name: str


class FlightSummary(BaseModel):
    flight_id: str
    number: str
    origin: str
    destination: str
    departs_at_ist: str = Field(description="Local departure time in India, e.g. 2026-12-09 06:10 IST")
    arrives_at_ist: str
    status: str
    seats_left: int
    from_price_inr: int = Field(description="Cheapest available seat, in rupees")


class CabinAvailability(BaseModel):
    cabin: str
    seats_available: int
    from_price_inr: int | None


class SeatAvailability(BaseModel):
    flight_id: str
    number: str
    route: str
    status: str
    by_cabin: list[CabinAvailability]
    available_seats: list[str] = Field(description="Up to 30 free seat numbers, cheapest cabin last")
    truncated: bool = Field(description="True if more free seats exist than are listed")


class Passenger(BaseModel):
    name: str
    seat: str
    cabin: str
    price_inr: int


class TimelineEvent(BaseModel):
    at_ist: str
    status: str
    note: str


class BookingSummary(BaseModel):
    booking_id: str
    status: str
    flight_number: str
    route: str
    departs_at_ist: str
    passengers: int
    total_inr: int


class BookingStatus(BaseModel):
    booking_id: str
    status: str
    meaning: str = Field(description="What this status means for the customer, in plain words")
    next_step: str | None = Field(description="What the customer can do now, if anything")
    money: str = Field(description="Where the customer's money stands: not charged, charged, or refunded")
    flight_number: str
    route: str
    departs_at_ist: str
    passengers: list[Passenger]
    total_inr: int
    hold_expires_at_ist: str | None
    timeline: list[TimelineEvent]
