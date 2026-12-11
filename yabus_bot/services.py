"""Cached BusAPI lookups shared by the cogs (public data only)."""

from __future__ import annotations

from typing import Any

from .busapi import BusAPIClient
from .cache import TTLCache


class TransitData:
    ROUTE_SEARCH_TTL = 300
    ROUTE_STATIC_TTL = 3600
    REALTIME_TTL = 10
    STOP_SEARCH_TTL = 300
    BIKE_TTL = 30
    BIKE_CITIES_TTL = 86400

    def __init__(self, api: BusAPIClient, cache: TTLCache | None = None) -> None:
        self.api = api
        self.cache = cache or TTLCache(max_entries=2048)

    async def search_routes(self, query: str) -> list[dict[str, Any]]:
        query = query.strip()
        return await self.cache.get_or_load(
            ("routes", query.lower()), self.ROUTE_SEARCH_TTL, lambda: self.api.search_routes(query, limit=50)
        )

    async def route_static(self, routeid: str) -> dict[str, Any]:
        return await self.cache.get_or_load(
            ("static", routeid), self.ROUTE_STATIC_TTL, lambda: self.api.route_stops(routeid)
        )

    async def route_realtime(self, routeid: str, *, force: bool = False) -> dict[str, Any]:
        if force:
            self.cache.invalidate(("rt", routeid))
        return await self.cache.get_or_load(("rt", routeid), self.REALTIME_TTL, lambda: self.api.route_realtime(routeid))

    async def batch_realtime(self, routeids: list[str]) -> dict[str, Any]:
        unique = list(dict.fromkeys(routeids))[:25]
        found: dict[str, Any] = {}
        missing = []
        for routeid in unique:
            cached = self.cache.get(("rt", routeid))
            if cached is not None:
                found[routeid] = cached
            else:
                missing.append(routeid)
        if missing:
            fetched = await self.api.batch_realtime(missing)
            for routeid, snapshot in fetched.items():
                if isinstance(snapshot, dict):
                    self.cache.set(("rt", routeid), snapshot, self.REALTIME_TTL)
                    found[routeid] = snapshot
        return found

    async def search_stops(self, query: str) -> list[dict[str, Any]]:
        query = query.strip()
        return await self.cache.get_or_load(
            ("stops", query.lower()), self.STOP_SEARCH_TTL, lambda: self.api.search_stops(query, limit=60)
        )

    async def bike_cities(self) -> list[dict[str, Any]]:
        return await self.cache.get_or_load(("bike-cities",), self.BIKE_CITIES_TTL, self.api.bike_cities)

    async def bike_stations(self, city: str) -> list[dict[str, Any]]:
        return await self.cache.get_or_load(("bike", city), self.BIKE_TTL, lambda: self.api.bike_stations(city))


def route_choices(rows: list[dict[str, Any]], *, limit: int = 25) -> list[tuple[str, str]]:
    """(label, routeid) pairs for autocomplete, one per route."""
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        routeid = str(row.get("routeid") or "")
        if not routeid:
            continue
        entry = grouped.setdefault(
            routeid,
            {"name": row.get("route_name") or routeid, "city": row.get("city_code") or routeid[:3], "paths": []},
        )
        path_name = row.get("path_name")
        if path_name and path_name not in entry["paths"]:
            entry["paths"].append(path_name)
    choices = []
    for routeid, entry in list(grouped.items())[:limit]:
        label = f"{entry['name']}［{entry['city']}］"
        if entry["paths"]:
            label += " " + " / ".join(entry["paths"][:2])
        choices.append((label[:100], routeid))
    return choices
