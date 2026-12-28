"""Turning what riders type into routes and stops. Pure functions, no I/O.

Ranking follows the app (``lib/core/route_search_ranking.dart``): the kind of
match first, then the rider's own cities, then how close the name is.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from . import regions
from .formatting import RoutePath, RouteView, StopRow, direction_label, is_destination, local_name, truncate
from .i18n import EN

# An autocomplete value, as opposed to typed text.
_ROUTE_ID = re.compile(rf"(?:{'|'.join(regions.REGIONS)})[A-Za-z0-9_-]+")
_STOP_VALUE = re.compile(r"([A-Z]{3}):(.+)")
# "307莒光往撫遠街" -> 307, "藍1往山外" -> 藍1, "F801月眉路56號" -> F801.
_NUMBER = re.compile(r"\D{0,6}?\d+[A-Za-z]?")
# Same name this close together: one place to a rider (both kerbs, several poles).
SAME_PLACE_METERS = 400.0

EXACT = 0
UNMATCHED = 6


@dataclass(frozen=True)
class RouteChoice:
    routeid: str
    name: str
    name_en: str = ""
    directions: tuple[str, ...] = ()
    directions_en: tuple[str, ...] = ()
    pathid: int | None = None  # of its first direction

    @property
    def region(self) -> str:
        return regions.region_code(self.routeid)

    @property
    def number(self) -> str:
        return route_number(self.name)

    def title(self, language: str) -> str:
        # Four Taipei routes are all "307" in English; keep the full name too.
        if language == EN and self.name_en and self.name_en != self.name:
            return f"{self.name_en} / {self.name}"
        return self.name

    def where(self, language: str) -> str:
        """Where it goes, without repeating what the name already says."""
        if language == EN and any(is_destination(name, self.name_en) for name in self.directions_en):
            names, route_name = self.directions_en, self.name_en
        else:
            names, route_name = self.directions, self.name
        known = list(dict.fromkeys(name for name in names if is_destination(name, route_name)))
        shown = [name for name in known if name not in self.name]
        if len(shown) > 1:
            return " ↔ ".join(shown[:2])
        if shown:
            return direction_label(language, shown[0])
        # Without any destination, at least tell two same-named directions apart.
        return "" if known or len(names) > 1 else direction_label(language, None, pathid=self.pathid)

    def summary(self, language: str) -> str:
        city = regions.region_name(self.region, language)
        return " · ".join(part for part in (city, self.where(language)) if part)

    def label(self, language: str) -> str:
        """One line for an autocomplete list."""
        parts = (self.title(language), regions.region_name(self.region, language), self.where(language))
        return truncate("｜".join(part for part in parts if part), 100)


def route_number(name: str) -> str:
    match = _NUMBER.match(name.strip())
    return match.group(0) if match else ""


def _split_names(joined: Any) -> tuple[str, ...]:
    return tuple(part.strip() for part in str(joined or "").split(" / ") if part.strip())


def route_choices(rows: Iterable[dict[str, Any]]) -> list[RouteChoice]:
    """BusAPI route-search rows, one choice per route, in the order received."""
    found: dict[str, RouteChoice] = {}
    for row in rows:
        routeid = str(row.get("routeid") or "")
        if routeid and routeid not in found:
            pathid = row.get("pathid")
            found[routeid] = RouteChoice(
                routeid=routeid,
                name=str(row.get("route_name") or routeid).strip(),
                name_en=str(row.get("route_name_en") or "").strip(),
                directions=_split_names(row.get("path_name")),
                directions_en=_split_names(row.get("path_name_en")),
                pathid=int(pathid) if pathid is not None else None,
            )
    return list(found.values())


def choice_of(route: RouteView) -> RouteChoice:
    """A loaded route as a choice, to remember it or list it next to others."""
    return RouteChoice(
        routeid=route.routeid,
        name=route.name,
        name_en=route.name_en,
        directions=tuple(path.name for path in route.paths),
        directions_en=tuple(path.name_en for path in route.paths if path.name_en),
        pathid=route.paths[0].pathid if route.paths else None,
    )


def is_route_id(text: str) -> bool:
    return bool(_ROUTE_ID.fullmatch(text.strip()))


def match_tier(choice: RouteChoice, query: str) -> int:
    """How a route matches: 0 exact name or number ... 6 not at all."""
    needle = regions.normalize(query)
    names = [regions.normalize(name) for name in (choice.name, choice.name_en) if name]
    if needle in names or needle == regions.normalize(choice.number):
        return EXACT
    if any(name.startswith(needle) for name in names):
        return 1
    if any(needle in name for name in names):
        return 2
    if needle == choice.routeid.casefold():
        return 3
    if any(needle in regions.normalize(name) for name in (*choice.directions, *choice.directions_en)):
        return 5
    return UNMATCHED


def natural_key(text: str) -> list[tuple[int, int, str]]:
    """Sorts "9" before "10" and keeps letters and digits comparable."""
    return [
        (0, int(part), "") if part.isdecimal() else (1, 0, part.casefold())
        for part in re.split(r"(\d+)", text)
        if part
    ]


def rank_routes(choices: Iterable[RouteChoice], query: str, preferred: Sequence[str] = ()) -> list[RouteChoice]:
    preferred = tuple(preferred)
    length = len(regions.normalize(query))

    def key(choice: RouteChoice) -> tuple[Any, ...]:
        gap = min(abs(len(name) - length) for name in (choice.name, choice.name_en or choice.name))
        return (
            match_tier(choice, query), regions.rank(choice.region, preferred), gap,
            natural_key(choice.name), choice.routeid,
        )

    return sorted(choices, key=key)


def best_route(ranked: Sequence[RouteChoice], query: str, preferred: Sequence[str] = ()) -> RouteChoice | None:
    """The route clearly meant by typed text, or None when the rider should choose."""
    if len(ranked) == 1:
        return ranked[0]
    exact = [choice for choice in ranked if match_tier(choice, query) == EXACT]
    if len(exact) == 1:
        return exact[0]
    # "300" exists in many cities, but this rider keeps looking at one of them.
    for region in preferred:
        local = [choice for choice in exact if choice.region == region]
        if local:
            return local[0] if len(local) == 1 else None
    return None


def related_routes(current: RouteChoice, rows: Iterable[RouteChoice]) -> list[RouteChoice]:
    """Other routes with the same number in the same city: variants and return trips."""
    if not current.number:
        return []
    return sorted(
        (
            choice for choice in rows
            if choice.routeid != current.routeid
            and choice.region == current.region
            and regions.normalize(choice.number) == regions.normalize(current.number)
        ),
        key=lambda choice: (natural_key(choice.name), choice.routeid),
    )


def return_route(current: RouteChoice, related: Iterable[RouteChoice]) -> RouteChoice | None:
    """The other direction, when the authority publishes each direction as a route.

    Taipei's 307 is "307莒光往撫遠街" and "307莒光往板橋前站"; elsewhere both share
    a name and only the direction differs. None unless there is exactly one.
    """
    if len(current.directions) > 1:
        return None
    stem, towards, _ = current.name.partition("往")

    def is_return(other: RouteChoice) -> bool:
        if len(other.directions) > 1:
            return False
        if towards:
            other_stem, other_towards, _ = other.name.partition("往")
            return bool(other_towards) and other_stem.strip() == stem.strip()
        return other.name == current.name and other.pathid != current.pathid

    candidates = [other for other in related if is_return(other)]
    opposite = [other for other in candidates if other.pathid != current.pathid] or candidates
    return opposite[0] if len(opposite) == 1 else None


# --- stops of one route --------------------------------------------------------------


def parse_path_stop(value: str | None) -> tuple[int, str] | None:
    """An autocomplete value ``"{pathid}:{stopid}"``; None for typed text."""
    pathid, separator, stopid = (value or "").strip().partition(":")
    if not separator or not stopid or not pathid.isdecimal():
        return None
    return int(pathid), stopid


def find_stops(route: RouteView, text: str, *, pathid: int | None = None) -> list[tuple[RoutePath, StopRow]]:
    """Stops matching an autocomplete value, a stop ID or a (partial) name.

    Only the best kind of match is returned, so an exact name is not drowned by
    longer names containing it.
    """
    encoded = parse_path_stop(text)
    if encoded is not None:
        pathid, text = encoded
    paths = [path for path in route.paths if pathid is None or path.pathid == pathid]
    needle = regions.normalize(text)
    if not needle:
        return []

    def names(row: StopRow) -> list[str]:
        return [regions.normalize(name) for name in (row.name, row.name_en) if name]

    tests = (
        lambda row: row.stopid == text.strip(),
        lambda row: needle in names(row),
        lambda row: any(name.startswith(needle) for name in names(row)),
        lambda row: any(needle in name for name in names(row)),
    )
    for test in tests:
        found: dict[tuple[int, str], tuple[RoutePath, StopRow]] = {}
        for path in paths:
            for row in path.stops:
                if test(row):
                    # A loop passes its terminal twice; the first visit is the one to board at.
                    found.setdefault((path.pathid, row.stopid), (path, row))
        if found:
            return list(found.values())
    return []


# --- stops across routes -------------------------------------------------------------


@dataclass(frozen=True)
class StopPlace:
    """A stop as riders think of it: a name somewhere, whoever's buses call there."""

    name: str
    region: str
    name_en: str = ""
    lat: float | None = None
    lon: float | None = None

    @property
    def value(self) -> str:
        return f"{self.region}:{self.name}"[:100]

    def label(self, language: str) -> str:
        return truncate(f"{local_name(language, self.name, self.name_en)}｜{regions.region_name(self.region, language)}", 100)


def parse_stop_value(value: str) -> tuple[str | None, str]:
    """``"TPE:臺北車站(忠孝)"`` -> ``("TPE", ...)``; typed text has no region."""
    match = _STOP_VALUE.fullmatch(value.strip())
    if match and match.group(1) in regions.REGIONS:
        return match.group(1), match.group(2)
    return None, value.strip()


def same_place(row: dict[str, Any], other: dict[str, Any]) -> bool:
    try:
        here = (float(row["lat"]), float(row["lon"]))
        there = (float(other["lat"]), float(other["lon"]))
    except (KeyError, TypeError, ValueError):
        return False
    if (0.0, 0.0) in (here, there):
        return False
    return regions.distance_m(*here, *there) <= SAME_PLACE_METERS


def _region_of_row(row: dict[str, Any]) -> str:
    return str(row.get("city_code") or regions.region_code(str(row.get("routeid") or "")))


def stop_places(rows: Iterable[dict[str, Any]], preferred: Sequence[str] = ()) -> list[StopPlace]:
    """Distinct places among stop-search rows, best matches first.

    Taipei and New Taipei routes share kerbs, so rows with one name close
    together are one place, filed under the city with the most routes there.
    """
    clusters: dict[str, list[list[dict[str, Any]]]] = {}
    order: list[list[dict[str, Any]]] = []
    for row in rows:
        name = str(row.get("stop_name") or "").strip()
        if not name:
            continue
        for cluster in clusters.setdefault(regions.normalize(name), []):
            if _region_of_row(cluster[0]) == _region_of_row(row) or same_place(cluster[0], row):
                cluster.append(row)
                break
        else:
            cluster = [row]
            clusters[regions.normalize(name)].append(cluster)
            order.append(cluster)

    places = []
    for cluster in order:
        codes = [_region_of_row(row) for row in cluster]
        region = max(dict.fromkeys(codes), key=codes.count)
        head = next(row for row in cluster if _region_of_row(row) == region)
        places.append(StopPlace(
            name=str(head["stop_name"]).strip(), region=region, name_en=str(head.get("stop_name_en") or "").strip(),
            lat=head.get("lat"), lon=head.get("lon"),
        ))
    if preferred:
        places.sort(key=lambda place: list(preferred).index(place.region) if place.region in preferred else len(preferred))
    return places


def best_place(places: Sequence[StopPlace], query: str, preferred: Sequence[str] = ()) -> StopPlace | None:
    """The stop clearly meant by typed text, or None when the rider should choose."""
    if len(places) == 1:
        return places[0]
    exact = [place for place in places if regions.normalize(place.name) == regions.normalize(query)]
    if len(exact) == 1:
        return exact[0]
    return next((place for region in preferred for place in exact if place.region == region), None)


def rows_at(rows: Iterable[dict[str, Any]], name: str, region: str) -> list[dict[str, Any]]:
    """Rows of one place: this exact name in ``region``, plus other authorities' routes at the same kerbs."""
    wanted = regions.normalize(name)
    exact = [row for row in rows if regions.normalize(str(row.get("stop_name") or "")) == wanted]
    anchors = [row for row in exact if _region_of_row(row) == region]
    return [
        row for row in exact
        if _region_of_row(row) == region or any(same_place(row, anchor) for anchor in anchors)
    ]


def direct_routes(from_rows: Iterable[dict[str, Any]], to_rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Route directions that call at both ends, in the right order.

    Each result is the boarding row plus ``dest_stopid``, ``dest_name`` and
    ``stops_between``. Where a direction has several fitting stops, because it is
    a loop or a big interchange has more than one, the shortest ride counts.
    """
    arrivals: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in to_rows:
        arrivals.setdefault((str(row["routeid"]), int(row["pathid"])), []).append(row)
    best: dict[tuple[str, int], dict[str, Any]] = {}
    for row in from_rows:
        key = (str(row["routeid"]), int(row["pathid"]))
        for dest in arrivals.get(key, ()):
            between = int(dest["seq"]) - int(row["seq"])
            if between > 0 and (key not in best or between < best[key]["stops_between"]):
                best[key] = {
                    **row,
                    "dest_stopid": dest["stopid"],
                    "dest_name": dest["stop_name"],
                    "dest_name_en": dest.get("stop_name_en"),
                    "stops_between": between,
                }
    return list(best.values())


def doubtful_routes(from_rows: Iterable[dict[str, Any]], to_rows: Iterable[dict[str, Any]],
                    found: Iterable[dict[str, Any]]) -> list[str]:
    """Routes ``direct_routes`` may have been wrong to leave out.

    A search knows one stop per direction. Where a loop calls at its terminal
    twice, that is the first time, so a ride back there looks like the wrong way.
    Most routes that look so are simply the way back of one that was ``found``;
    in Taiwan's timetables hardly any of those (1 in 1000) has another ride.
    """
    right = {str(row["routeid"]) for row in found}
    ends = {(str(row["routeid"]), int(row["pathid"])): row for row in to_rows}
    doubtful = []
    for row in from_rows:
        routeid = str(row["routeid"])
        dest = ends.get((routeid, int(row["pathid"])))
        if dest is not None and routeid not in right and int(dest["seq"]) < int(row["seq"]):
            doubtful.append(routeid)
    return list(dict.fromkeys(doubtful))


def every_call(rows: Iterable[dict[str, Any]], static: dict[str, Any], end: str) -> list[dict[str, Any]]:
    """The rows of one route, once for each of its stops that ``end`` (a suggestion's value, or typed text) means."""
    region, name = parse_stop_value(end)
    wanted = regions.normalize(name if region else regions.split_region(name)[1])

    def meant(stop: dict[str, Any]) -> bool:
        zh, en = (regions.normalize(str(stop.get(key) or "")) for key in ("name", "name_en"))
        return zh == wanted if region else wanted in zh or wanted in en

    stops = {int(path["pathid"]): path.get("stops") or [] for path in static.get("paths") or []}
    return [
        {**row, **{key: stop.get(key) for key in ("stopid", "seq", "lat", "lon")},
         "stop_name": stop.get("name"), "stop_name_en": stop.get("name_en")}
        for row in rows if str(row["routeid"]) == str(static.get("routeid"))
        for stop in stops.get(int(row["pathid"]), ()) if meant(stop)
    ]
