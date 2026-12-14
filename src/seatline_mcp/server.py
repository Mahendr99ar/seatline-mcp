"""The MCP server. Five read-only tools over the Seatline gateway.

Design choices that matter:
  * Read-only on purpose. An agent that can look things up but not book or cancel
    cannot spend a customer's money by mistake. Writes belong behind a confirmation step.
  * Outputs are typed models, so the agent gets a schema and a bad field fails loudly.
  * Money is returned in rupees, times in India time, because that is what a customer asks about.
  * Seatline authorises every call itself. This server never sees another user's data.
"""
from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, AsyncIterator

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from .client import SeatlineClient, SeatlineError
from .explain import guide, money
from .models import (
    Airport,
    BookingStatus,
    BookingSummary,
    CabinAvailability,
    FlightSummary,
    Passenger,
    SeatAvailability,
    TimelineEvent,
)

logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs stay out of the logs

IST = timezone(timedelta(hours=5, minutes=30), "IST")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MAX_SEATS_LISTED = 30
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def ist(iso: str | None) -> str:
    """'2026-12-09T00:40:00.000Z' -> '2026-12-09 06:10 IST'."""
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(IST)
    return dt.strftime("%Y-%m-%d %H:%M IST")


def rupees(paise: int | None) -> int:
    return round((paise or 0) / 100)


def need_uuid(value: str, what: str) -> str:
    if not UUID_RE.match(value):
        raise SeatlineError(f"{what} must be a UUID like 71fe325d-d511-4a09-92cb-2ffa45cc55a0.")
    return value.lower()


def flight_summary(f: dict) -> FlightSummary:
    return FlightSummary(
        flight_id=f["id"],
        number=f["number"],
        origin=f["origin"],
        destination=f["destination"],
        departs_at_ist=ist(f["departsAt"]),
        arrives_at_ist=ist(f["arrivesAt"]),
        status=f["status"],
        seats_left=f["seatsLeft"],
        from_price_inr=rupees(f["fromPaise"]),
    )


def build_server(client: SeatlineClient | None = None) -> MCPServer:
    """Build the server. Tests pass a client wired to a fake transport; production reads the environment."""
    holder: dict[str, SeatlineClient] = {}

    def api() -> SeatlineClient:
        if "c" not in holder:
            holder["c"] = client or SeatlineClient.from_env()
        return holder["c"]

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if "c" in holder:
                await holder["c"].aclose()

    mcp = MCPServer(
        "seatline",
        instructions=(
            "Look up Seatline flights, seat availability and a customer's bookings. All tools are read-only. "
            "Times are India time and prices are in rupees. For a booking question, call get_booking_status: "
            "it explains what the status means, what the customer can do next, and where their money stands."
        ),
        lifespan=lifespan,
    )

    @mcp.tool(annotations=READ_ONLY)
    async def list_airports() -> list[Airport]:
        """List every airport Seatline flies to, with its three-letter code. Use it to turn a city name into a code."""
        rows = await api().get("/api/airports")
        return [Airport(code=r["code"], city=r["city"], name=r["name"]) for r in rows]

    @mcp.tool(annotations=READ_ONLY)
    async def search_flights(
        origin: Annotated[str, Field(pattern=r"^[A-Z]{3}$", description="Three capital letters, e.g. DEL")],
        destination: Annotated[str, Field(pattern=r"^[A-Z]{3}$", description="Three capital letters, e.g. BOM")],
        date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="Calendar day in India, YYYY-MM-DD")],
    ) -> list[FlightSummary]:
        """Find upcoming flights on a route for one day. Flights that already left are not returned."""
        rows = await api().get("/api/flights", params={"from": origin, "to": destination, "date": date})
        return [flight_summary(r) for r in rows]

    @mcp.tool(annotations=READ_ONLY)
    async def get_seat_availability(
        flight_id: Annotated[str, Field(description="Flight id from search_flights")],
        cabin: Annotated[str | None, Field(description="Optional: economy or business")] = None,
    ) -> SeatAvailability:
        """Show how many seats are free in each cabin, and list free seat numbers (at most 30)."""
        flight_id = need_uuid(flight_id, "flight_id")
        f = await api().get(f"/api/flights/{flight_id}")
        free = [s for s in f["seats"] if s["available"]]
        cabins: dict[str, list[dict]] = {}
        for s in free:
            cabins.setdefault(s["cabin"], []).append(s)
        by_cabin = [
            CabinAvailability(cabin=c, seats_available=len(v), from_price_inr=rupees(min(x["pricePaise"] for x in v)))
            for c, v in sorted(cabins.items())
        ]
        if cabin:
            wanted = cabin.lower()
            if wanted not in {c.cabin for c in by_cabin}:
                by_cabin = [c for c in by_cabin if c.cabin == wanted]
            free = [s for s in free if s["cabin"] == wanted]
        listed = free[:MAX_SEATS_LISTED]
        return SeatAvailability(
            flight_id=f["id"],
            number=f["number"],
            route=f"{f['origin']} to {f['destination']}",
            status=f["status"],
            by_cabin=by_cabin,
            available_seats=[s["seat"] for s in listed],
            truncated=len(free) > len(listed),
        )

    @mcp.tool(annotations=READ_ONLY)
    async def list_my_bookings() -> list[BookingSummary]:
        """List the signed-in customer's bookings, newest first (at most 100)."""
        rows = await api().get("/api/bookings", auth=True)
        return [
            BookingSummary(
                booking_id=b["id"],
                status=b["status"],
                flight_number=b["flight"]["number"],
                route=f"{b['flight']['origin']} to {b['flight']['destination']}",
                departs_at_ist=ist(b["flight"]["departsAt"]),
                passengers=len(b["passengers"]),
                total_inr=rupees(b["totalPaise"]),
            )
            for b in rows
        ]

    @mcp.tool(annotations=READ_ONLY)
    async def get_booking_status(
        booking_id: Annotated[str, Field(description="Booking id from list_my_bookings")],
    ) -> BookingStatus:
        """Explain one booking: its status in plain words, what to do next, where the money stands, and its timeline."""
        booking_id = need_uuid(booking_id, "booking_id")
        b = await api().get(f"/api/bookings/{booking_id}", auth=True)
        meaning, next_step = guide(b["status"])
        return BookingStatus(
            booking_id=b["id"],
            status=b["status"],
            meaning=meaning,
            next_step=next_step,
            money=money(b.get("paymentId"), b.get("refundId")),
            flight_number=b["flight"]["number"],
            route=f"{b['flight']['origin']} to {b['flight']['destination']}",
            departs_at_ist=ist(b["flight"]["departsAt"]),
            passengers=[
                Passenger(name=p["name"], seat=p["seat"], cabin=p["cabin"], price_inr=rupees(p["pricePaise"]))
                for p in b["passengers"]
            ],
            total_inr=rupees(b["totalPaise"]),
            hold_expires_at_ist=ist(b["expiresAt"]) if b["status"] == "HELD" and b.get("expiresAt") else None,
            timeline=[TimelineEvent(at_ist=ist(h["at"]), status=h["status"], note=h["note"]) for h in b.get("history", [])],
        )

    return mcp


def main() -> None:
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
