"""Cached BusAPI lookups shared by the commands and screens.

Everything here is public data except :meth:`TransitData.favorites`, which is
kept for two minutes so autocomplete can offer them.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, TypeVar

from . import applinks, regions
from .busapi import BusAPIClient, BusAPIError
from .cache import TTLCache
from .formatting import (
    Arrival,
    RouteView,
    bike_station_name,
    bucket_arrivals,
    bucket_estimate,
    build_route_view,
    wait_key,
)
from .i18n import EN, ZH
from .search import (
    RouteChoice,
    StopPlace,
    best_route,
    choice_of,
    direct_routes,
    doubtful_routes,
    every_call,
    is_route_id,
    natural_key,
    parse_stop_value,
    rank_routes,
    related_routes,
    route_choices,
    rows_at,
    stop_places,
)

log = logging.getLogger(__name__)

T = TypeVar("T")

# BusAPI's caps: rows per stop search and routes per realtime batch.
STOP_ROWS = 100
BATCH = 25
# Routes whose stops one search for direct routes looks through. Each is a request, and a rider has 60 a minute.
DOUBTFUL_ROUTES = 20


def _has_all_named(name: str, rows: list[dict[str, Any]]) -> bool:
    """Whether a full search still has every stop of exactly this name: they come first, so if anything follows them."""
    return regions.normalize(rows[-1]["stop_name"]) != regions.normalize(name)


def _is_outage(exc: Exception) -> bool:
    return isinstance(exc, BusAPIError) and exc.is_outage


async def within(seconds: float, lookup: Awaitable[T], default: T) -> T:
    """``lookup``, or ``default`` if it fails or takes too long.

    For extras a reply should not wait for. Cached lookups carry on in the
    background, so the next request usually has them.
    """
    try:
        return await asyncio.wait_for(lookup, seconds)
    except (TimeoutError, BusAPIError):
        return default


@dataclass
class RoutePage:
    """A route and what is worth showing next to it."""

    route: RouteView
    related: list[RouteChoice] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class StopCall:
    """One route direction calling at a stop, with its next arrival."""

    routeid: str
    pathid: int
    stopid: str
    route: RouteChoice
    stop_name: str
    stop_name_en: str = ""
    eta: int | None = None
    message: str = ""
    arriving: bool = False
    arrivals: list[Arrival] = field(default_factory=list)
    # Only for direct-route searches.
    dest_stopid: str | None = None
    dest_name: str = ""
    dest_name_en: str = ""
    stops_between: int = 0
    ride: int | None = None


@dataclass(kw_only=True)
class Calls:
    """Route directions calling at a stop, or going from one stop to another."""

    calls: list[StopCall]
    realtime: bool = True
    # A search returns at most 100 route directions; a big interchange may have more.
    partial: bool = False


@dataclass(kw_only=True)
class StopBoardData(Calls):
    place: StopPlace


def _bucket(snapshot: dict[str, Any] | None, pathid: int, stopid: str) -> dict[str, Any] | None:
    for path in (snapshot or {}).get("paths") or []:
        if path.get("pathid") == pathid:
            for bucket in path.get("stops") or []:
                if str(bucket.get("stopid")) == stopid:
                    return bucket
    return None


def stop_calls(rows: Iterable[dict[str, Any]], snapshots: dict[str, Any], *, now: float | None = None) -> list[StopCall]:
    """Stop-search rows with their realtime."""
    calls = []
    # A loop calls at its terminal twice, under one stop ID.
    distinct = {(str(row["routeid"]), int(row["pathid"]), str(row["stopid"])): row for row in rows}
    for row in distinct.values():
        choice = route_choices([row])[0]
        call = StopCall(
            routeid=choice.routeid, pathid=int(row["pathid"]), stopid=str(row["stopid"]), route=choice,
            stop_name=str(row.get("stop_name") or ""), stop_name_en=str(row.get("stop_name_en") or ""),
            dest_stopid=str(row["dest_stopid"]) if row.get("dest_stopid") is not None else None,
            dest_name=str(row.get("dest_name") or ""), dest_name_en=str(row.get("dest_name_en") or ""),
            stops_between=int(row.get("stops_between") or 0),
        )
        snapshot = snapshots.get(call.routeid)
        bucket = _bucket(snapshot, call.pathid, call.stopid)
        if snapshot and bucket:
            reference = snapshot.get("eta_reference_at")
            call.eta, call.arriving = bucket_estimate(bucket, reference_at=reference, now=now)
            call.message = str(bucket.get("message") or "")
            call.arrivals = bucket_arrivals(bucket, reference_at=reference, now=now)
            if call.dest_stopid is not None:
                dest = _bucket(snapshot, call.pathid, call.dest_stopid)
                due = {a.plate: a.seconds for a in bucket_arrivals(dest or {}, reference_at=reference, now=now) if a.plate}
                rides = [due[a.plate] - a.seconds for a in call.arrivals if a.plate in due]
                call.ride = min((ride for ride in rides if ride > 0), default=None)
        calls.append(call)
    return calls


class TransitData:
    # Routes, stops and timetables. Searching stops is hard work for BusAPI, and the answer rarely changes.
    STATIC_TTL = 3600
    REALTIME_TTL = 10
    ALERTS_TTL = 600
    HOLIDAYS_TTL = 86400
    BIKE_TTL = 30
    BIKE_NAMES_TTL = 21600
    FAVORITES_TTL = 120
    # While BusAPI is down, routes and stops may be this much older than usual.
    KEEP_STALE = 6 * 3600
    # How long a route waits for its alerts and sibling routes.
    EXTRAS_WITHIN = 2.0
    # With fewer stops than this in the rider's own city, the whole country is searched too.
    ENOUGH_PLACES = 8
    NATIONWIDE_WITHIN = 1.2
    # How long a stop waits for neighbouring cities' routes, and for those a search had no room for.
    COMPLETE_WITHIN = 5.0

    def __init__(self, api: BusAPIClient, cache: TTLCache | None = None, *, user: int | None = None) -> None:
        self.api = api
        # Up to ~100 KB an entry. "is None", as an empty cache is falsy.
        self.cache = TTLCache(max_entries=512) if cache is None else cache
        self.user = user

    def as_user(self, user_id: int) -> TransitData:
        """The same data, with lookups counted against this person's rate limit."""
        return TransitData(self.api, self.cache, user=user_id)

    async def _slow_changing(self, key: tuple[Any, ...], ttl: float, loader: Callable[[], Awaitable[T]]) -> T:
        return await self.cache.get_or_load(key, ttl, loader, keep_stale=self.KEEP_STALE, stale_if=_is_outage)

    # --- routes -----------------------------------------------------------------------

    async def _search_routes(self, query: str, city: str | None) -> list[RouteChoice]:
        rows = await self._slow_changing(
            ("routes", city, query), self.STATIC_TTL,
            lambda: self.api.search_routes(query, city=city, limit=STOP_ROWS if city else 50, user=self.user),
        )
        return route_choices(rows)

    async def find_routes(self, text: str, preferred: Sequence[str] = ()) -> list[RouteChoice]:
        """Routes for typed text such as ``307`` or ``台中 300``, best match first."""
        codes, query = regions.split_region(text, route=True)
        found = await self._matching(query, codes, preferred) if codes else []
        # The city may have been part of a name after all.
        return found or await self._matching(regions.normalize(text), (), preferred)

    async def _matching(self, query: str, codes: tuple[str, ...], preferred: Sequence[str]) -> list[RouteChoice]:
        if not query:
            return []
        # BusAPI matches route names literally, and both 台 and 臺 are in use.
        spellings = dict.fromkeys((query, query.replace("台", "臺")))
        results = await asyncio.gather(
            *(self._search_routes(spelling, code) for spelling in spellings for code in (codes or (None,)))
        )
        unique = {choice.routeid: choice for result in results for choice in result}
        return rank_routes(unique.values(), query, preferred)

    async def resolve_route(self, text: str, preferred: Sequence[str] = ()) -> tuple[RouteChoice | None, list[RouteChoice]]:
        """What typed text means: the route if that is clear, and every candidate."""
        ranked = await self.find_routes(text, preferred)
        return best_route(ranked, regions.split_region(text, route=True)[1], preferred), ranked

    async def related_routes(self, current: RouteChoice) -> list[RouteChoice]:
        if not current.number:
            return []
        return related_routes(current, await self._search_routes(current.number, current.region))

    async def route_static(self, routeid: str) -> dict[str, Any]:
        return await self._slow_changing(
            ("static", routeid), self.STATIC_TTL, lambda: self.api.route_stops(routeid, user=self.user)
        )

    async def route_realtime(self, routeid: str, *, force: bool = False) -> dict[str, Any]:
        if force:
            self.cache.invalidate(("rt", routeid))
        return await self.cache.get_or_load(
            ("rt", routeid), self.REALTIME_TTL, lambda: self.api.route_realtime(routeid, user=self.user)
        )

    async def load_route(self, routeid: str, *, force: bool = False) -> RouteView:
        static, snapshot = await asyncio.gather(self.route_static(routeid), self._realtime_if_any(routeid, force))
        return build_route_view(static, snapshot)

    async def route_page(self, routeid: str) -> RoutePage:
        async def related() -> list[RouteChoice]:
            return await self.related_routes(choice_of(build_route_view(await self.route_static(routeid), None)))

        route, others, alerts = await asyncio.gather(
            self.load_route(routeid),
            within(self.EXTRAS_WITHIN, related(), []),
            within(self.EXTRAS_WITHIN, self.alerts(routeid), []),
        )
        return RoutePage(route, others, alerts)

    async def _realtime_if_any(self, routeid: str, force: bool) -> dict[str, Any] | None:
        try:
            return await self.route_realtime(routeid, force=force)
        except BusAPIError as exc:
            if exc.status == 404 or exc.is_rate_limited:
                raise
            # Static stops are still useful without realtime data.
            log.info("realtime unavailable for %s: %s", routeid, exc)
            return None

    async def batch_realtime(self, routeids: Iterable[str]) -> dict[str, Any]:
        """Snapshots by route ID; routes BusAPI could not answer for are left out."""
        found: dict[str, Any] = {}
        missing = []
        for routeid in dict.fromkeys(routeids):
            cached = self.cache.get(("rt", routeid))
            if cached is not None:
                found[routeid] = cached
            elif is_route_id(routeid):  # One malformed ID would fail the whole batch.
                missing.append(routeid)
        batches = [missing[index:index + BATCH] for index in range(0, len(missing), BATCH)]
        results = await asyncio.gather(
            *(self.api.batch_realtime(batch, user=self.user) for batch in batches), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BusAPIError):
                log.info("batch realtime unavailable: %s", result)
                continue
            if isinstance(result, BaseException):
                raise result
            for routeid, snapshot in result.items():
                if isinstance(snapshot, dict):
                    self.cache.set(("rt", routeid), snapshot, self.REALTIME_TTL)
                    found[routeid] = snapshot
        return found

    async def schedule(self, routeid: str) -> list[dict[str, Any]]:
        return await self._slow_changing(
            ("schedule", routeid), self.STATIC_TTL, lambda: self.api.route_schedule(routeid, user=self.user)
        )

    async def operators(self, routeid: str) -> list[dict[str, Any]]:
        return await self._slow_changing(
            ("operators", routeid), self.STATIC_TTL, lambda: self.api.route_operators(routeid, user=self.user)
        )

    async def alerts(self, routeid: str) -> list[dict[str, Any]]:
        return await self.cache.get_or_load(
            ("alerts", routeid), self.ALERTS_TTL, lambda: self.api.route_alerts(routeid, user=self.user)
        )

    async def holidays(self, year: int) -> dict[date, bool]:
        """Days that differ from the usual week: holidays, and make-up working Saturdays (False)."""
        rows = await self._slow_changing(
            ("holidays", year), self.HOLIDAYS_TTL, lambda: self.api.holidays(year, user=self.user)
        )
        return {date.fromisoformat(row["date"]): bool(row.get("isHoliday", True)) for row in rows}

    # --- stops ------------------------------------------------------------------------

    async def _search_stops(self, query: str, cities: tuple[str, ...]) -> list[dict[str, Any]]:
        query = query.strip().lower().replace("臺", "台")  # The same to BusAPI, so look it up once.
        return await self._slow_changing(
            ("stops", query, cities), self.STATIC_TTL,
            lambda: self.api.search_stops(query, cities=cities, limit=STOP_ROWS, user=self.user),
        )

    async def find_places(self, text: str, preferred: Sequence[str] = ()) -> list[StopPlace]:
        """Stops for typed text such as ``市政府`` or ``台中 市政府``.

        BusAPI reads every stop of the cities it searches. The whole country
        takes a second or two and is then cut off at 100 rows, so the city the
        rider is most likely in (``preferred``) goes first.
        """
        codes, query = regions.split_region(text)
        if not query:
            return []
        if codes:
            rows = await self._search_stops(query, codes)
            if rows:
                return stop_places(rows)
            query = regions.normalize(text)  # The city may have been part of a name after all.
        if not preferred:
            return stop_places(await self._search_stops(query, ()))
        rows = await self._search_stops(query, (preferred[0],))
        if len(stop_places(rows)) < self.ENOUGH_PLACES:
            nationwide = self._search_stops(query, ())
            rows = [*rows, *(await within(self.NATIONWIDE_WITHIN, nationwide, []) if rows else await nationwide)]
        return stop_places(rows, preferred)

    async def _whole(self, query: str, region: str, *, exact: bool = False) -> tuple[list[dict[str, Any]], bool]:
        """A city's own search rows, and whether that is all there is.

        ``exact``: whether all stops of that very name are there is enough.

        One big interchange can fill a search. The station lookup has no such
        cap, but takes several seconds and knows only one physical station, not
        what else the search had no room for.
        """
        rows = await self._search_stops(query, (region,))
        if len(rows) < STOP_ROWS or (exact and _has_all_named(query, rows)):
            return rows, True
        name, stopid = rows[0]["stop_name"], str(rows[0]["stopid"])
        if any(regions.normalize(row["stop_name"]) != regions.normalize(name) for row in rows):
            return rows, False
        station = await within(self.COMPLETE_WITHIN, self._slow_changing(
            ("station", region, stopid), self.STATIC_TTL, lambda: self.api.resolve_station(region, stopid, user=self.user),
        ), None)
        if station is None:
            return rows, False
        known = {(str(row["routeid"]), int(row["pathid"])): row for row in rows}
        for side in station.get("sides") or []:
            for route in side.get("routes") or []:
                known.setdefault((str(route["routeid"]), int(route["pathid"])), {
                    **route, "stop_name": name, "stop_name_en": rows[0].get("stop_name_en"),
                    "lat": side.get("lat"), "lon": side.get("lon"), "city_code": region,
                })
        return list(known.values()), exact

    async def _nearby(self, query: str, region: str, *, exact: bool = False) -> tuple[list[dict[str, Any]], bool]:
        """Search rows of the cities around one, and whether that is all there is.

        ``exact``: whether all stops of that very name are there is enough.

        Not together with the city's own: a search covering more cities takes
        longer, yet has no more room.
        """
        _, *others = regions.with_neighbours(region)

        async def search() -> tuple[list[dict[str, Any]], bool]:
            rows = await self._search_stops(query, tuple(others))
            if len(rows) < STOP_ROWS:
                return rows, True
            parts = await asyncio.gather(*(self._search_stops(query, (code,)) for code in others))
            whole = all(len(part) < STOP_ROWS or (exact and _has_all_named(query, part)) for part in parts)
            return [row for part in parts for row in part], whole

        return await within(self.COMPLETE_WITHIN, search(), ([], False)) if others else ([], True)

    async def _rows_like(self, text: str, region: str) -> tuple[list[dict[str, Any]], bool]:
        """Rows of every stop with ``text`` in its name, in and around a city, and whether some may be missing."""
        (home, whole), (nearby, nearby_whole) = await asyncio.gather(self._whole(text, region), self._nearby(text, region))
        return [*home, *nearby], not (whole and nearby_whole)

    async def _rows_at(self, name: str, region: str) -> tuple[list[dict[str, Any]], bool]:
        """Rows of one stop, and whether some may be missing."""
        (home, whole), (nearby, nearby_whole) = await asyncio.gather(
            self._whole(name, region, exact=True), self._nearby(name, region, exact=True)
        )
        return rows_at([*home, *nearby], name, region), not (whole and nearby_whole)

    async def stop_board(self, place: StopPlace) -> StopBoardData:
        """Every route at a place with its next arrival, soonest first."""
        rows, partial = await self._rows_at(place.name, place.region)
        if rows and place.lat is None:  # Known by name only, as from autocomplete.
            found = stop_places(rows, (place.region,))[0]
            place = replace(place, name_en=place.name_en or found.name_en, lat=found.lat, lon=found.lon)
        calls, realtime = await self._with_arrivals(rows)
        return StopBoardData(place=place, calls=calls, realtime=realtime, partial=partial)

    async def direct(self, origin: str, dest: str, home: str) -> Calls:
        """Routes from one stop to another without changing, soonest departure first.

        Each end is a suggestion's value, for that very stop, or typed text for
        every stop containing it ("臺北車站" covers all of that station's stops)
        in or around the city it names, or else ``home``.
        """

        async def rows(end: str) -> tuple[list[dict[str, Any]], bool]:
            region, name = parse_stop_value(end)
            if region is not None:
                return await self._rows_at(name, region)
            codes, text = regions.split_region(name)
            return await self._rows_like(text, codes[0] if codes else home) if text else ([], False)

        (from_rows, from_partial), (to_rows, to_partial) = await asyncio.gather(rows(origin), rows(dest))
        found = direct_routes(from_rows, to_rows)
        doubtful = doubtful_routes(from_rows, to_rows, found)
        partial = from_partial or to_partial or len(doubtful) > DOUBTFUL_ROUTES
        for static in await asyncio.gather(
            *(within(self.COMPLETE_WITHIN, self.route_static(routeid), None) for routeid in doubtful[:DOUBTFUL_ROUTES])
        ):
            if static is None:
                partial = True
            else:
                found += direct_routes(every_call(from_rows, static, origin), every_call(to_rows, static, dest))
        calls, realtime = await self._with_arrivals(found)
        return Calls(calls=calls, realtime=realtime, partial=partial)

    async def _with_arrivals(self, rows: list[dict[str, Any]]) -> tuple[list[StopCall], bool]:
        snapshots = await self.batch_realtime(str(row["routeid"]) for row in rows)
        return by_arrival(stop_calls(rows, snapshots)), bool(snapshots) or not rows

    # --- YouBike ----------------------------------------------------------------------

    async def bike_stations(self, city: str) -> list[dict[str, Any]]:
        return await self.cache.get_or_load(
            ("bike", city), self.BIKE_TTL, lambda: self.api.bike_stations(city, user=self.user)
        )

    async def bike_station_names(self, city: str) -> list[dict[str, str]]:
        """Names only: the full list is ~700 KB for Taipei, too much to hold on to."""

        async def load() -> list[dict[str, str]]:
            return [
                {"name": bike_station_name(station, ZH), "name_en": bike_station_name(station, EN)}
                for station in await self.bike_stations(city)
            ]

        return await self._slow_changing(("bike-names", city), self.BIKE_NAMES_TTL, load)

    async def bikes_near(self, lat: float, lon: float, *, radius: int = 500) -> list[dict[str, Any]]:
        """Stations around a point, nearest first."""
        cities = regions.bike_cities_near(lat, lon)
        results = await asyncio.gather(
            *(self.api.bike_stations(city, near=(lat, lon), radius=radius, user=self.user) for city in cities)
        )
        return sorted((s for result in results for s in result), key=lambda s: s.get("distance_meters") or 0)

    # --- the rider's own favorites ------------------------------------------------------

    async def favorites(self, *, fresh: bool = False) -> dict[str, Any]:
        """The rider's cloud favorites. Raises like any account call if not linked."""
        user = self.user
        assert user is not None
        key = ("favorites", user)
        if fresh:
            self.cache.invalidate(key)
        return await self.cache.get_or_load(key, self.FAVORITES_TTL, lambda: self.api.favorites(user))

    async def favorites_if_linked(self) -> dict[str, Any]:
        """For suggestions: empty when not linked, which is remembered so typing does not keep asking."""
        unlinked = ("unlinked", self.user)
        if self.cache.get(unlinked):
            return {}
        try:
            return await self.favorites()
        except BusAPIError as exc:
            if exc.is_not_linked or exc.code in {"auth_required", "service_not_configured"}:
                self.cache.set(unlinked, True, self.FAVORITES_TTL)
            return {}

    async def check_account(self) -> None:
        """Raise what an account call would, before the rider fills in a form for nothing."""
        with suppress(TimeoutError):  # A form has to open within three seconds; let its submission find out.
            await asyncio.wait_for(self.favorites(), self.EXTRAS_WITHIN)

    def forget_account(self) -> None:
        """After linking or unlinking."""
        self.cache.invalidate(("favorites", self.user))
        self.cache.invalidate(("unlinked", self.user))


def by_arrival(calls: Iterable[StopCall], *, now: float | None = None) -> list[StopCall]:
    return sorted(calls, key=lambda call: (wait_key(call.eta, call.message, now=now), natural_key(call.route.name), call.routeid))


def favorite_items(document: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """``(group, item)`` pairs of a favorites document, in the app's order."""
    return [
        (str(group), item)
        for group, items in (document.get("groups") or {}).items()
        for item in items or []
        if isinstance(item, dict)
    ]


def favorite_place(item: dict[str, Any]) -> StopPlace | None:
    """The stop a favorite is about, if any, whichever routes call there."""
    if item.get("type") == "station" and item.get("stationName"):
        return StopPlace(str(item["stationName"]), regions.provider_region(str(item.get("provider") or "")))
    if item.get("routeId") and item.get("stopName"):
        return StopPlace(str(item["stopName"]), regions.region_code(str(item["routeId"])))
    return None


def is_favorite_stop(item: dict[str, Any], stopid: str) -> bool:
    """Whether a "boarding" favorite means this stop. Older ones only have the app's hashed ID."""
    raw, hashed = item.get("rawStopId"), item.get("stopId")
    return (raw is not None and stopid == str(raw)) or (hashed is not None and applinks.stop_id(stopid) == int(hashed))


def favorite_estimate(item: dict[str, Any], snapshot: dict[str, Any] | None) -> tuple[int | None, str, bool]:
    """``(seconds, message, arriving)`` for a "boarding" favorite."""
    if snapshot is None:
        return None, "", False
    for path in snapshot.get("paths") or []:
        if path.get("pathid") == int(item.get("pathId") or 0):
            for bucket in path.get("stops") or []:
                if is_favorite_stop(item, str(bucket.get("stopid"))):
                    seconds, arriving = bucket_estimate(bucket, reference_at=snapshot.get("eta_reference_at"))
                    return seconds, str(bucket.get("message") or ""), arriving
    return None, "", False


def favorite_stop(item: dict[str, Any], route: RouteView) -> tuple[int, str] | None:
    """The ``(pathid, stopid)`` of a "boarding" favorite on its loaded route."""
    pathid = int(item.get("pathId") or 0)
    path = route.path(pathid)
    return next(((pathid, row.stopid) for row in path.stops if is_favorite_stop(item, row.stopid)), None) if path else None
