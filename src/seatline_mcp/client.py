"""A small async client for the Seatline gateway.

It signs in once, keeps the token in memory, and signs in again once if the token
is refused. Failures are turned into SeatlineError with a message an agent can act on.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError


class SeatlineError(ToolError):
    """A failure the agent can read and act on. The message never contains the token or password.

    It subclasses ToolError on purpose: the MCP server shows the text of a ToolError to the model and
    hides the text of any other exception, so a bug cannot leak internals but a known failure is explained.
    """


class SeatlineClient:
    def __init__(
        self,
        base_url: str,
        email: str,
        password: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._email = email
        self._password = password
        self._token: str | None = None
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    @classmethod
    def from_env(cls) -> "SeatlineClient":
        missing = [k for k in ("SEATLINE_URL", "SEATLINE_EMAIL", "SEATLINE_PASSWORD") if not os.environ.get(k)]
        if missing:
            raise SeatlineError(f"Missing environment variables: {', '.join(missing)}")
        return cls(os.environ["SEATLINE_URL"], os.environ["SEATLINE_EMAIL"], os.environ["SEATLINE_PASSWORD"])

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _login(self) -> None:
        r = await self._send("POST", "/api/auth/login", json={"email": self._email, "password": self._password})
        if r.status_code == 401:
            raise SeatlineError("Seatline rejected the configured account. Check SEATLINE_EMAIL and SEATLINE_PASSWORD.")
        self._raise_for(r)
        self._token = r.json()["token"]

    async def _send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            return await self._http.request(method, path, **kw)
        except httpx.TimeoutException:
            raise SeatlineError("Seatline did not answer in time. Try again shortly.") from None
        except httpx.TransportError:
            raise SeatlineError("Seatline is unreachable right now.") from None

    @staticmethod
    def _raise_for(r: httpx.Response) -> None:
        if r.status_code < 400:
            return
        try:
            body = r.json()
            detail = body.get("message") or body.get("error") or ""
            issues = body.get("details")
            if isinstance(issues, list) and issues:
                detail = "; ".join(f"{i.get('path')}: {i.get('message')}" for i in issues if isinstance(i, dict))
        except (ValueError, AttributeError):
            detail = ""
        if r.status_code == 404:
            raise SeatlineError(detail or "Not found.")
        if r.status_code == 429:
            wait = r.headers.get("retry-after")
            raise SeatlineError(f"Seatline is rate limiting requests. Retry in {wait or 'a few'} seconds.")
        if r.status_code in (400, 422):
            raise SeatlineError(f"Seatline rejected the request: {detail or 'invalid input'}")
        if r.status_code >= 500:
            raise SeatlineError("Seatline had an internal error. Try again shortly.")
        raise SeatlineError(detail or f"Seatline returned HTTP {r.status_code}.")

    async def get(self, path: str, *, auth: bool = False, params: dict[str, Any] | None = None) -> Any:
        """GET a JSON resource. auth=True sends the signed-in user's token, signing in first if needed."""
        for attempt in (1, 2):
            headers: dict[str, str] = {}
            if auth:
                if self._token is None:
                    await self._login()
                headers["authorization"] = f"Bearer {self._token}"
            r = await self._send("GET", path, params=params, headers=headers)
            if auth and r.status_code == 401 and attempt == 1:
                self._token = None  # expired or revoked: sign in once more
                continue
            self._raise_for(r)
            return r.json()
        raise SeatlineError("Seatline kept refusing the token.")
