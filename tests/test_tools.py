"""Tool behaviour against a fake gateway. No network and no running Seatline needed."""
from __future__ import annotations

import httpx
import pytest
from mcp.client import Client

from seatline_mcp.client import SeatlineClient
from seatline_mcp.explain import STATUS_GUIDE
from seatline_mcp.server import build_server

from fakes import BOOKING_ID, FLIGHT_ID, Gateway, booking, flight, ok, seats

ALL_STATUSES = ["NEW", "HELD", "PAYING", "CONFIRMED", "REJECTED", "EXPIRED", "PAYMENT_FAILED", "FAILED", "CANCELLED", "CANCELLED_BY_AIRLINE"]


def make(gw: Gateway, password="right-password"):
    return build_server(SeatlineClient("http://seatline.test", "a@b.co", password, transport=gw.transport()))


async def call(gw, name, args=None, password="right-password"):
    async with Client(make(gw, password)) as c:
        return await c.call_tool(name, args or {})


async def test_five_read_only_tools():
    async with Client(make(Gateway())) as c:
        tools = (await c.list_tools()).tools
    assert {t.name for t in tools} == {"list_airports", "search_flights", "get_seat_availability", "list_my_bookings", "get_booking_status"}
    assert all(t.annotations.read_only_hint is True and t.annotations.destructive_hint is False for t in tools)


async def test_search_converts_paise_to_rupees_and_utc_to_ist():
    gw = Gateway()
    gw.routes[("GET", "/api/flights")] = ok([flight()])
    r = await call(gw, "search_flights", {"origin": "DEL", "destination": "BOM", "date": "2026-12-09"})
    f = r.structured_content["result"][0]
    assert f["from_price_inr"] == 6400
    assert f["departs_at_ist"] == "2026-12-09 06:10 IST"
    q = dict(gw.requests[-1].url.params)
    assert q == {"from": "DEL", "to": "BOM", "date": "2026-12-09"}


@pytest.mark.parametrize("args", [
    {"origin": "del", "destination": "BOM", "date": "2026-12-09"},
    {"origin": "DEL", "destination": "BOMBAY", "date": "2026-12-09"},
    {"origin": "DEL", "destination": "BOM", "date": "09/12/2026"},
])
async def test_bad_search_input_is_refused_before_any_request(args):
    gw = Gateway()
    r = await call(gw, "search_flights", args)
    assert r.is_error
    assert gw.requests == []


async def test_seat_availability_counts_cabins_and_truncates():
    gw = Gateway()
    gw.routes[("GET", f"/api/flights/{FLIGHT_ID}")] = ok({**flight(), "seats": seats(40, 6, taken={"1A", "7B"})})
    r = (await call(gw, "get_seat_availability", {"flight_id": FLIGHT_ID})).structured_content
    by = {c["cabin"]: c for c in r["by_cabin"]}
    assert by["business"]["seats_available"] == 5 and by["economy"]["seats_available"] == 39
    assert by["business"]["from_price_inr"] == 19200
    assert len(r["available_seats"]) == 30 and r["truncated"] is True
    assert "1A" not in r["available_seats"]


async def test_seat_availability_cabin_filter():
    gw = Gateway()
    gw.routes[("GET", f"/api/flights/{FLIGHT_ID}")] = ok({**flight(), "seats": seats(40, 6)})
    r = (await call(gw, "get_seat_availability", {"flight_id": FLIGHT_ID, "cabin": "business"})).structured_content
    assert r["available_seats"] == [f"{i}A" for i in range(1, 7)] and r["truncated"] is False


async def test_bad_ids_are_refused_before_any_request():
    gw = Gateway()
    for name, arg in (("get_seat_availability", "flight_id"), ("get_booking_status", "booking_id")):
        r = await call(gw, name, {arg: "not-a-uuid"})
        assert r.is_error and "UUID" in r.content[0].text
    assert gw.requests == []


async def test_unknown_flight_gives_a_clear_error():
    r = await call(Gateway(), "get_seat_availability", {"flight_id": FLIGHT_ID})
    assert r.is_error and "No such flight" in r.content[0].text


@pytest.mark.parametrize("status", ALL_STATUSES)
async def test_every_status_has_a_plain_language_meaning(status):
    assert status in STATUS_GUIDE
    gw = Gateway()
    gw.routes[("GET", f"/api/bookings/{BOOKING_ID}")] = ok(booking(status=status))
    r = (await call(gw, "get_booking_status", {"booking_id": BOOKING_ID})).structured_content
    assert r["status"] == status and len(r["meaning"]) > 10


@pytest.mark.parametrize("payment,refund,expected", [(None, None, "Not charged."), ("p1", None, "Charged."), ("p1", "r1", "Refunded in full.")])
async def test_money_state_comes_from_the_booking_not_the_status(payment, refund, expected):
    gw = Gateway()
    gw.routes[("GET", f"/api/bookings/{BOOKING_ID}")] = ok(booking(status="CANCELLED_BY_AIRLINE", payment=payment, refund=refund))
    r = (await call(gw, "get_booking_status", {"booking_id": BOOKING_ID})).structured_content
    assert r["money"] == expected


async def test_hold_expiry_is_only_shown_while_held():
    gw = Gateway()
    gw.routes[("GET", f"/api/bookings/{BOOKING_ID}")] = ok(booking(status="HELD", payment=None))
    held = (await call(gw, "get_booking_status", {"booking_id": BOOKING_ID})).structured_content
    gw.routes[("GET", f"/api/bookings/{BOOKING_ID}")] = ok(booking(status="CONFIRMED"))
    done = (await call(gw, "get_booking_status", {"booking_id": BOOKING_ID})).structured_content
    assert held["hold_expires_at_ist"] == "2026-12-08 14:53 IST" and done["hold_expires_at_ist"] is None


async def test_expired_token_triggers_one_fresh_sign_in():
    gw = Gateway()
    state = {"n": 0}

    def first_call_rejects(req):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(401, json={"error": "unauthorized", "message": "expired"})
        return httpx.Response(200, json=[])

    gw.routes[("GET", "/api/bookings")] = first_call_rejects
    r = await call(gw, "list_my_bookings")
    assert not r.is_error and gw.logins == 2


async def test_wrong_password_is_an_error_that_never_echoes_the_password():
    gw = Gateway()
    gw.routes[("GET", "/api/bookings")] = ok([])
    r = await call(gw, "list_my_bookings", password="hunter2-secret")
    text = r.content[0].text
    assert r.is_error and "hunter2-secret" not in text and "SEATLINE_PASSWORD" in text


async def test_rate_limit_and_outage_messages():
    gw = Gateway()
    gw.routes[("GET", "/api/airports")] = lambda _r: httpx.Response(429, headers={"retry-after": "7"}, json={"error": "rate_limited", "message": "slow"})
    assert "Retry in 7 seconds" in (await call(gw, "list_airports")).content[0].text
    gw.routes[("GET", "/api/airports")] = lambda _r: httpx.Response(500, json={"error": "internal", "message": "stack trace here"})
    r = await call(gw, "list_airports")
    assert "internal error" in r.content[0].text and "stack trace" not in r.content[0].text


async def test_timeout_and_connection_errors_are_readable():
    def boom(kind):
        def h(_req):
            raise kind("x")
        return h

    for exc, words in ((httpx.ReadTimeout, "did not answer in time"), (httpx.ConnectError, "unreachable")):
        c = SeatlineClient("http://seatline.test", "a@b.co", "p", transport=httpx.MockTransport(boom(exc)))
        async with Client(build_server(c)) as cl:
            r = await cl.call_tool("list_airports", {})
        assert r.is_error and words in r.content[0].text
