"""What each person looked up last, so the next lookup needs less typing.

In memory only: nothing is written to disk or sent anywhere, a restart clears
it, and so does "Clear recent" in ``/bus menu``.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field

from .regions import INTERCITY
from .search import RouteChoice, StopPlace

ROUTES_KEPT = 8
STOPS_KEPT = 8


@dataclass
class _Recent:
    routes: OrderedDict[str, RouteChoice] = field(default_factory=OrderedDict)
    stops: OrderedDict[str, StopPlace] = field(default_factory=OrderedDict)
    regions: OrderedDict[str, None] = field(default_factory=OrderedDict)


class RecentLookups:
    def __init__(self, *, max_users: int = 2000) -> None:  # ~10 KB each
        self._users: OrderedDict[int, _Recent] = OrderedDict()
        self._max_users = max_users

    def _touch(self, user_id: int, region: str) -> _Recent:
        recent = self._users.setdefault(user_id, _Recent())
        self._users.move_to_end(user_id)
        while len(self._users) > self._max_users:
            self._users.popitem(last=False)
        if region != INTERCITY:  # Not a place, so it says nothing about where the rider is.
            recent.regions[region] = None
            recent.regions.move_to_end(region)
        return recent

    def add_route(self, user_id: int, route: RouteChoice) -> None:
        _keep(self._touch(user_id, route.region).routes, route.routeid, route, ROUTES_KEPT)

    def add_stop(self, user_id: int, place: StopPlace) -> None:
        _keep(self._touch(user_id, place.region).stops, place.value, place, STOPS_KEPT)

    def routes(self, user_id: int) -> list[RouteChoice]:
        """Most recent first."""
        recent = self._users.get(user_id)
        return list(reversed(recent.routes.values())) if recent else []

    def stops(self, user_id: int) -> list[StopPlace]:
        recent = self._users.get(user_id)
        return list(reversed(recent.stops.values())) if recent else []

    def regions(self, user_id: int) -> tuple[str, ...]:
        """Cities the rider looked at, most recent first: their matches rank higher."""
        recent = self._users.get(user_id)
        return tuple(reversed(recent.regions)) if recent else ()

    def forget(self, user_id: int) -> None:
        self._users.pop(user_id, None)


def _keep(items: OrderedDict, key: str, value: object, limit: int) -> None:
    items[key] = value
    items.move_to_end(key)
    while len(items) > limit:
        items.popitem(last=False)
