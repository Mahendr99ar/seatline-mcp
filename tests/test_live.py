"""End to end: the real server over stdio, against a real running Seatline stack.

Run with SEATLINE_URL=http://localhost:8080 pytest -m live. Skipped when it is not set.
Each run registers fresh users, so it never depends on or touches existing accounts.
"""
from __future__ import annotations

import os
import random
import sys
import uuid
from datetime import date, timedelta

import httpx
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

BASE = os.environ.get("SEATLINE_URL")
pytestmark = [pytest.mark.live, pytest.mark.skipif(not BASE, reason="SEATLINE_URL not set")]
PASSWORD = "live-test-password-1"


def register(label: str) -> dict:
    email = f"{label}-{uuid.uuid4().hex[:8]}@example.com"
    r = httpx.post(f"{BASE}/api/auth/register", json={"email": email, "name": label.title(), "password": PASSWORD}, timeout=15)
    r.raise_for_status()
    return {"email": email, "token": r.json()["token"]}


def mcp_for(user: dict) -> Client:
    env = {**os.environ, "SEATLINE_URL": BASE, "SEATLINE_EMAIL": user["email"], "SEATLINE_PASSWORD": PASSWORD}
    return Client(StdioServerParameters(command=sys.executable, args=["-m", "seatline_mcp"], env=env))


def api(user: dict, method: str, path: str, **kw):
    h = {"authorization": f"Bearer {user['token']}", **kw.pop("headers", {})}
    return httpx.request(method, f"{BASE}{path}", headers=h, timeout=15, **kw)


def tomorrow_flight() -> dict:
    d = (date.today() + timedelta(days=1)).isoformat()
    r = httpx.get(f"{BASE}/api/flights", params={"from": "DEL", "to": "BOM", "date": d}, timeout=15)
    r.raise_for_status()
    return r.json()[0]


def book(user: dict, flight_id: str, seat: str) -> dict:
    body = {"flightId": flight_id, "passengers": [{"name": "Asha Rao", "age": 31, "seat": seat}]}
    r = api(user, "POST", "/api/bookings", json=body, headers={"idempotency-key": uuid.uuid4().hex})
    assert r.status_code == 201, r.text
    return r.json()


def free_seat(flight_id: str, cabin="economy") -> str:
    seats = httpx.get(f"{BASE}/api/flights/{flight_id}", timeout=15).json()["seats"]
    return random.choice([s["seat"] for s in seats if s["available"] and s["cabin"] == cabin])


@pytest.fixture(scope="module")
def alice():
    return register("alice")


@pytest.fixture(scope="module")
def bob():
    return register("bob")


async def test_lists_the_five_tools_over_stdio(alice):
    async with mcp_for(alice) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == {"list_airports", "search_flights", "get_seat_availability", "list_my_bookings", "get_booking_status"}


async def test_search_and_seat_counts_agree_with_the_real_api(alice):
    f = tomorrow_flight()
    async with mcp_for(alice) as c:
        found = (await c.call_tool("search_flights", {"origin": "DEL", "destination": "BOM", "date": (date.today() + timedelta(days=1)).isoformat()})).structured_content["result"]
        seats = (await c.call_tool("get_seat_availability", {"flight_id": f["id"]})).structured_content
    assert any(x["flight_id"] == f["id"] for x in found)
    assert sum(c["seats_available"] for c in seats["by_cabin"]) == next(x["seats_left"] for x in found if x["flight_id"] == f["id"])


async def test_booking_lifecycle_is_explained_at_every_step(alice):
    f = tomorrow_flight()
    seat = free_seat(f["id"])
    b = book(alice, f["id"], seat)
    async with mcp_for(alice) as c:
        held = (await c.call_tool("get_booking_status", {"booking_id": b["id"]})).structured_content
        assert held["status"] == "HELD" and held["money"] == "Not charged." and held["hold_expires_at_ist"]

        assert api(alice, "POST", f"/api/bookings/{b['id']}/pay", json={"method": "mock_card"}).status_code in (200, 202)
        done = (await c.call_tool("get_booking_status", {"booking_id": b["id"]})).structured_content
        assert done["status"] == "CONFIRMED" and done["money"] == "Charged." and done["hold_expires_at_ist"] is None
        assert [t["status"] for t in done["timeline"]] == ["NEW", "HELD", "PAYING", "CONFIRMED"]

        gone = (await c.call_tool("get_seat_availability", {"flight_id": f["id"]})).structured_content
        assert seat not in gone["available_seats"] or gone["truncated"]  # a booked seat is never offered

        assert api(alice, "POST", f"/api/bookings/{b['id']}/cancel").status_code == 200
        cancelled = (await c.call_tool("get_booking_status", {"booking_id": b["id"]})).structured_content
        assert cancelled["status"] == "CANCELLED" and cancelled["money"] == "Refunded in full."


async def test_declined_card_is_explained_as_not_charged(alice):
    f = tomorrow_flight()
    b = book(alice, f["id"], free_seat(f["id"]))
    api(alice, "POST", f"/api/bookings/{b['id']}/pay", json={"method": "mock_card_declined"})
    async with mcp_for(alice) as c:
        r = (await c.call_tool("get_booking_status", {"booking_id": b["id"]})).structured_content
    assert r["status"] == "PAYMENT_FAILED" and r["money"] == "Not charged." and "declined" in r["meaning"]


async def test_list_my_bookings_shows_only_my_own(alice, bob):
    f = tomorrow_flight()
    mine = book(alice, f["id"], free_seat(f["id"]))
    async with mcp_for(alice) as a, mcp_for(bob) as b:
        a_ids = {x["booking_id"] for x in (await a.call_tool("list_my_bookings", {})).structured_content["result"]}
        b_ids = {x["booking_id"] for x in (await b.call_tool("list_my_bookings", {})).structured_content["result"]}
    assert mine["id"] in a_ids and mine["id"] not in b_ids


async def test_another_customers_booking_is_a_clear_not_found(alice, bob):
    f = tomorrow_flight()
    mine = book(alice, f["id"], free_seat(f["id"]))
    async with mcp_for(bob) as c:
        r = await c.call_tool("get_booking_status", {"booking_id": mine["id"]})
    assert r.is_error and "Alice" not in r.content[0].text and "alice" not in r.content[0].text.lower()
