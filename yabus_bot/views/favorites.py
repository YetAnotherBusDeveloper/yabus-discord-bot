"""The rider's cloud favorites with arrivals."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import discord

from ..embeds import favorites_embed
from ..formatting import truncate
from ..i18n import t
from ..services import favorite_items, favorite_place, favorite_stop
from ..ui import LiveView, OwnerView, Pages, Rider, UserError
from . import routes, stops

PER_PAGE = 20


class FavoritesBoard(LiveView):
    """Favorites in the app's groups. Picking one opens it."""

    def __init__(self, rider: Rider) -> None:
        super().__init__(rider)
        self.pages = Pages(PER_PAGE)
        self.items: list[tuple[str, dict[str, Any]]] = []
        self.snapshots: dict[str, Any] = {}
        # Every favorite a menu of this board has listed, by the option's value.
        self._listed: dict[str, dict[str, Any]] = {}

    async def load(self, *, force: bool = False) -> None:
        self.items = favorite_items(await self.transit.favorites(fresh=force))
        self.snapshots = await self.transit.batch_realtime(
            str(item["routeId"]) for _, item in self.items if item.get("type", "boarding") == "boarding" and item.get("routeId")
        )

    def render(self) -> dict[str, Any]:
        language, shown = self.language, self.pages.of(self.items)
        self.clear_items()
        # Not positions: the favorites may be changed in the app while the menu is open.
        listed = {favorite_key(item): item for _, item in shown}
        self._listed.update(listed)
        self.add_select("favorite", self._on_favorite, t(language, "fav.open"),
                        [favorite_option(item, key) for key, item in listed.items()], row=0)
        self.pages.add_buttons(self, self.items, self.redraw, row=1)
        if self.items:
            self.add_refresh_buttons(row=1)
        page = self.pages.label(language, self.items) if len(self.items) > PER_PAGE else ""
        return {"content": None, "embed": favorites_embed(language, shown, self.snapshots, page=page), "view": self}

    async def _on_favorite(self, interaction: discord.Interaction, value: str) -> None:
        await self.show(interaction)  # Resets the menu, so the same favorite can be picked again.
        await (await open_favorite(self.rider, self._listed[value])).send(interaction)


def favorite_key(item: dict[str, Any]) -> str:
    """The same for the same favorite, wherever it is in the list."""
    return hashlib.blake2b(json.dumps(item, sort_keys=True).encode(), digest_size=12).hexdigest()


def favorite_option(item: dict[str, Any], value: str) -> discord.SelectOption:
    kind = item.get("type", "boarding")
    if kind == "station":
        label, detail = str(item.get("stationName") or item.get("stationId")), ""
    else:
        label, detail = str(item.get("routeName") or item.get("routeId")), str(item.get("stopName") or "")
    return discord.SelectOption(label=truncate(f"{label} {detail}".rstrip(), 100), value=value,
                                emoji={"route": "🚌", "station": "🚏"}.get(kind, "⭐"))


async def open_favorite(rider: Rider, item: dict[str, Any]) -> OwnerView:
    routeid = item.get("routeId")
    if not routeid:
        place = favorite_place(item)
        if place is None:
            raise UserError("error.stop_not_found")
        return await stops.open_board(rider, place)
    if item.get("type") == "route":
        return await routes.open_route(rider, str(routeid))
    route = await rider.transit.load_route(str(routeid))
    found = favorite_stop(item, route)
    if found is None:  # The stop has been moved or renumbered since; the route is still useful.
        return await routes.open_route(rider, str(routeid))
    return stops.StopCard(rider, route, *found)


async def open_favorites(rider: Rider) -> FavoritesBoard:
    board = FavoritesBoard(rider)
    await board.load(force=True)
    return board
