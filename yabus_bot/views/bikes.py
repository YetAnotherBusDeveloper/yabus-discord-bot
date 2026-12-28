"""YouBike stations, by name or around a stop."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ..embeds import bikes_embed
from ..formatting import bike_matches, local_name
from ..i18n import t
from ..search import StopPlace
from ..ui import LiveView, Rider, UserError

Stations = list[dict[str, Any]]


class BikeBoard(LiveView):
    def __init__(self, rider: Rider, title: str, find: Callable[[], Awaitable[Stations]], stations: Stations) -> None:
        super().__init__(rider)
        self.title = title
        self._find = find
        self.stations = stations

    async def load(self, *, force: bool = False) -> None:
        # A station that just dropped out of the feed should not empty the list.
        self.stations = await self._find() or self.stations

    def render(self) -> dict[str, Any]:
        self.clear_items()
        self.add_refresh_buttons(row=0)
        return {"content": None, "embed": bikes_embed(self.language, self.title, self.stations), "view": self}


async def open_bikes(rider: Rider, city: str, query: str) -> BikeBoard:
    """``city``: BusAPI's name for the system, such as ``Taipei``."""

    async def find() -> Stations:
        return bike_matches(await rider.transit.bike_stations(city), query)

    stations = await find()
    if not stations:
        raise UserError("bike.none", query=query)
    return BikeBoard(rider, t(rider.language, "bike.title", query=query), find, stations)


async def open_nearby(rider: Rider, place: StopPlace) -> BikeBoard:
    name = local_name(rider.language, place.name, place.name_en)

    async def find() -> Stations:
        return await rider.transit.bikes_near(place.lat or 0.0, place.lon or 0.0)

    stations = await find()
    if not stations:
        raise UserError("bike.none_nearby", stop=name)
    return BikeBoard(rider, t(rider.language, "bike.nearby_title", stop=name), find, stations)
