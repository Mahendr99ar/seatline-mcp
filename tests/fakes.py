"""A fake Seatline gateway on httpx.MockTransport, shaped like the real responses."""
from __future__ import annotations

import json
from typing import Callable

import httpx

FLIGHT_ID = "71fe325d-d511-4a09-92cb-2ffa45cc55a0"
BOOKING_ID = "f2065d08-8d94-40b5-b0be-38e23cc8a839"
TOKEN = "token-abc"


def flight(**kw):
    base = {
        "id": FLIGHT_ID, "number": "SL 100", "origin": "DEL", "destination": "BOM",
        "departsAt": "2026-12-09T00:40:00.000Z", "arrivesAt": "2026-12-09T02:50:00.000Z",
        "status": "scheduled", "seatsLeft": 120, "fromPaise": 640000,
    }
    return {**base, **kw}


def seats(n_economy=40, n_business=6, taken=()):
    rows = [{"seat": f"{i}A", "cabin": "business", "pricePaise": 1920000, "available": f"{i}A" not in taken} for i in range(1, n_business + 1)]
    rows += [{"seat": f"{i}B", "cabin": "economy", "pricePaise": 640000, "available": f"{i}B" not in taken} for i in range(7, 7 + n_economy)]
    return rows


def booking(status="CONFIRMED", payment="pay_1", refund=None, history=None, expires="2026-12-08T09:23:23.561Z"):
    return {
        "id": BOOKING_ID, "status": status,
        "flight": {"id": FLIGHT_ID, "number": "SL 100", "origin": "DEL", "destination": "BOM", "departsAt": "2026-12-09T00:40:00.000Z"},
        "passengers": [{"age": 31, "name": "Asha Rao", "seat": "10A", "cabin": "economy", "pricePaise": 640000}],
        "totalPaise": 640000, "expiresAt": expires, "paymentId": payment, "refundId": refund, "failure": None,
        "createdAt": "2026-12-08T09:13:23.528Z",
        "history": history or [{"at": "2026-12-08T09:13:23.530Z", "status": "NEW", "note": "Booking started"}],
    }


class Gateway:
    """Records every request. Override `routes` entries to change behaviour per test."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.logins = 0
        self.routes: dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]] = {}
        self.valid_tokens = {TOKEN}

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        key = (req.method, req.url.path)
        if key == ("POST", "/api/auth/login"):
            self.logins += 1
            body = json.loads(req.content)
            if body["password"] != "right-password":
                return httpx.Response(401, json={"error": "bad_credentials", "message": "Wrong email or password"})
            return httpx.Response(200, json={"token": TOKEN})
        if key in self.routes:
            if req.url.path.startswith("/api/bookings") and req.headers.get("authorization") != f"Bearer {TOKEN}":
                return httpx.Response(401, json={"error": "unauthorized", "message": "Sign in"})
            return self.routes[key](req)
        if req.url.path.startswith("/api/flights/") and req.method == "GET":
            return httpx.Response(404, json={"error": "not_found", "message": "No such flight"})
        return httpx.Response(404, json={"error": "not_found", "message": "No such route"})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def ok(data):
    return lambda _req: httpx.Response(200, json=data)
