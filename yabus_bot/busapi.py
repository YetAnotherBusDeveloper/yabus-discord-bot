"""Async client for BusAPI, the only data source of the bot.

Public transit endpoints work without credentials, but BusAPI then budgets
requests by IP address (60 a minute) and every Discord user would share the
bot's. So when a service token is configured, public lookups name the person
they are for as well, and each gets their own budget; it is not used for
anything else.

Account endpoints are called with the service token plus
``X-YABus-Discord-User``; BusAPI only honours that header for users who
approved a link on the YABus website, so the bot never decides on its own whose
data it may read.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from . import __version__

log = logging.getLogger(__name__)

SERVICE_TOKEN_HEADER = "X-YABus-Service-Token"
DISCORD_USER_HEADER = "X-YABus-Discord-User"
USER_AGENT = f"yabus-discord-bot/{__version__} (+https://github.com/YetAnotherBusDeveloper/yabus-discord-bot)"
CONNECT_TIMEOUT = 4.0


class BusAPIError(Exception):
    """An error response (or no response) from BusAPI."""

    def __init__(self, status: int, code: str, message: str, *, retry_after: float | None = None,
                 extra: dict[str, Any] | None = None) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.extra = extra or {}

    @property
    def is_not_linked(self) -> bool:
        return self.status == 403 and self.code == "not_linked"

    @property
    def is_primary_unavailable(self) -> bool:
        # Replicas answer account calls with this while the primary is down
        # (guest mode); public lookups keep working.
        return self.status == 503 and self.code == "primary_unavailable"

    @property
    def is_rate_limited(self) -> bool:
        return self.status == 429

    @property
    def is_unreachable(self) -> bool:
        return self.status == 0

    @property
    def is_outage(self) -> bool:
        """BusAPI's trouble rather than a bad request: older data beats none."""
        return self.is_unreachable or self.is_rate_limited or self.status >= 500


def _error_from_response(response: httpx.Response) -> BusAPIError:
    code = ""
    message = response.reason_phrase or f"HTTP {response.status_code}"
    extra: dict[str, Any] = {}
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str):
            message = detail
        elif detail is not None:
            message = str(detail)[:300]
        code = str(body.get("code") or "")
        extra = {key: value for key, value in body.items() if key not in {"detail", "code"}}
    if not code:
        code = {
            400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
            409: "conflict", 422: "invalid", 429: "rate_limited",
        }.get(response.status_code, "server_error" if response.status_code >= 500 else "error")
    retry_after = None
    header = response.headers.get("retry-after")
    if header:
        try:
            retry_after = float(header)
        except ValueError:
            retry_after = None
    return BusAPIError(response.status_code, code, message, retry_after=retry_after, extra=extra)


@dataclass(frozen=True)
class EventBatch:
    events: list[dict[str, Any]]
    lease_seconds: int


class BusAPIClient:
    def __init__(
        self,
        base_url: str,
        *,
        service_token: str = "",
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._service_token = service_token
        self._timeout = timeout
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            # Suggestions have to arrive within three seconds: keep connections open
            # between lookups, and try again when one cannot be made.
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=60),
            transport=transport or httpx.AsyncHTTPTransport(retries=1),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            follow_redirects=False,
        )

    @property
    def has_service_token(self) -> bool:
        return bool(self._service_token)

    async def aclose(self) -> None:
        await self._http.aclose()

    # --- plumbing -----------------------------------------------------------------

    def _headers(self, *, service: bool, discord_user: int | str | None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if service:
            if not self._service_token:
                raise BusAPIError(401, "service_not_configured", "BUSAPI_SERVICE_TOKEN is not configured.")
            headers[SERVICE_TOKEN_HEADER] = self._service_token
        if discord_user is not None:
            headers[DISCORD_USER_HEADER] = str(int(discord_user))
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        service: bool = False,
        discord_user: int | str | None = None,
        params: dict[str, Any] | None = None,
        json: Any = None,
        timeout: float | None = None,
        budget: int | None = None,
    ) -> Any:
        """``budget``: whose rate limit a public lookup counts against, if BusAPI knows the bot."""
        if budget is not None and self._service_token:
            headers = self._headers(service=True, discord_user=budget)
        else:
            headers = self._headers(service=service or discord_user is not None, discord_user=discord_user)
        seconds = timeout if timeout is not None else self._timeout
        try:
            response = await self._http.request(
                method,
                path,
                params=params,
                json=json,
                headers=headers,
                timeout=httpx.Timeout(seconds, connect=min(seconds, CONNECT_TIMEOUT)),
            )
        except httpx.TimeoutException as exc:
            raise BusAPIError(0, "timeout", "BusAPI did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise BusAPIError(0, "unreachable", f"BusAPI is unreachable: {type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise _error_from_response(response)
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    # --- public transit data ------------------------------------------------------------

    async def _public(self, path: str, user: int | None, **params: Any) -> Any:
        return await self._request("GET", f"/api/v1{path}", params=params or None, budget=user)

    async def search_routes(self, query: str, *, city: str | None = None, limit: int = 50,
                            user: int | None = None) -> list[dict[str, Any]]:
        path = f"/cities/{quote(city, safe='')}/routes" if city else "/routes"
        return await self._public(path, user, query=query, limit=limit)

    async def route_stops(self, routeid: str, *, user: int | None = None) -> dict[str, Any]:
        return await self._public(f"/routes/{quote(routeid, safe='')}/stops", user)

    async def route_realtime(self, routeid: str, *, user: int | None = None) -> dict[str, Any]:
        return await self._public(f"/routes/{quote(routeid, safe='')}/realtime", user, prefer_cached="true")

    async def batch_realtime(self, routeids: list[str], *, user: int | None = None) -> dict[str, Any]:
        """Snapshots for at most 25 routes (BusAPI's limit)."""
        if not routeids:
            return {}
        payload = await self._public(f"/batchroutes/{quote(','.join(routeids), safe=',')}/realtime", user)
        routes = payload.get("routes") if isinstance(payload, dict) else None
        return routes if isinstance(routes, dict) else {}

    async def route_schedule(self, routeid: str, *, user: int | None = None) -> list[dict[str, Any]]:
        return await self._public(f"/routes/{quote(routeid, safe='')}/schedule", user)

    async def route_operators(self, routeid: str, *, user: int | None = None) -> list[dict[str, Any]]:
        return await self._public(f"/routes/{quote(routeid, safe='')}/operators", user)

    async def route_alerts(self, routeid: str, *, user: int | None = None) -> list[dict[str, Any]]:
        payload = await self._public(f"/routes/{quote(routeid, safe='')}/alerts", user)
        return list(payload.get("alerts") or [])

    async def holidays(self, year: int, *, user: int | None = None) -> list[dict[str, Any]]:
        payload = await self._public("/holidays", user, year=year)
        return list(payload.get("holidays") or [])

    async def search_stops(self, query: str, *, cities: tuple[str, ...] = (), limit: int = 100,
                           user: int | None = None) -> list[dict[str, Any]]:
        scope = {"cities": ",".join(cities)} if cities else {}
        return await self._public("/stops/search", user, query=query, limit=limit, **scope)

    async def resolve_station(self, city: str, stopid: str, *, user: int | None = None) -> dict[str, Any]:
        return await self._public("/stations/resolve", user, city=city, stopid=stopid)

    async def bike_stations(self, city: str, *, near: tuple[float, float] | None = None, radius: int = 0,
                            user: int | None = None) -> list[dict[str, Any]]:
        around = {"lat": near[0], "lon": near[1], "radius": radius} if near else {}
        return await self._public("/bike/stations", user, city=city, **around)

    # --- service-only: linking and the event outbox ---------------------------------------

    async def create_link_request(self, discord_user_id: int, discord_name: str | None) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/integrations/discord/link-requests",
            service=True,
            json={"discord_user_id": str(discord_user_id), "discord_name": (discord_name or None)},
        )

    async def unlink(self, discord_user_id: int) -> bool:
        payload = await self._request(
            "POST", "/api/v1/integrations/discord/unlink", service=True,
            json={"discord_user_id": str(discord_user_id)},
        )
        return bool(payload.get("revoked"))

    async def lease_events(self, *, wait: float = 20.0, limit: int = 50) -> EventBatch:
        payload = await self._request(
            "GET",
            "/api/v1/integrations/discord/events",
            service=True,
            params={"wait": wait, "limit": limit},
            timeout=wait + 15.0,
        )
        return EventBatch(events=list(payload.get("events") or []), lease_seconds=int(payload.get("lease_seconds") or 60))

    async def ack_events(self, *, delivered: list[int], failed: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/integrations/discord/events/ack",
            service=True,
            json={"delivered": delivered, "failed": failed},
        )

    # --- account features, acting for a linked Discord user ------------------------------

    async def status(self, user: int) -> dict[str, Any]:
        return await self._request("GET", "/api/v1/account/integrations/status", discord_user=user)

    async def favorites(self, user: int) -> dict[str, Any]:
        return await self._request("GET", "/api/v1/account/favorites", discord_user=user)

    async def device_targets(self, user: int) -> list[dict[str, Any]]:
        payload = await self._request("GET", "/api/v1/account/devices/targets", discord_user=user)
        return list(payload.get("devices") or [])

    async def create_trip_request(
        self, user: int, *, device_id: str, routeid: str, pathid: int, board_stopid: str, dest_stopid: str
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/account/trip-requests",
            discord_user=user,
            json={
                "device_id": str(device_id),
                "routeid": routeid,
                "pathid": int(pathid),
                "board_stopid": str(board_stopid),
                "dest_stopid": str(dest_stopid),
            },
        )

    async def get_trip_request(self, user: int, request_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", f"/api/v1/account/trip-requests/{quote(request_id, safe='')}", discord_user=user
        )

    async def cancel_trip_request(self, user: int, request_id: str) -> dict[str, Any]:
        return await self._request(
            "POST", f"/api/v1/account/trip-requests/{quote(request_id, safe='')}/cancel", discord_user=user
        )

    async def list_reminders(self, user: int) -> list[dict[str, Any]]:
        payload = await self._request("GET", "/api/v1/account/reminders", discord_user=user)
        return list(payload.get("reminders") or [])

    async def create_reminder(self, user: int, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/v1/account/reminders", discord_user=user, json=body)

    async def update_reminder(self, user: int, reminder_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "PATCH", f"/api/v1/account/reminders/{quote(reminder_id, safe='')}", discord_user=user, json=body
        )

    async def delete_reminder(self, user: int, reminder_id: str) -> None:
        await self._request(
            "DELETE", f"/api/v1/account/reminders/{quote(reminder_id, safe='')}", discord_user=user
        )
