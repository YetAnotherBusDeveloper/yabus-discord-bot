"""A route's stops with arrivals."""

from __future__ import annotations

import time
from typing import Any

import discord

from .. import applinks
from ..embeds import route_embed
from ..formatting import RoutePath, format_eta, page_of_stop, truncate
from ..i18n import t
from ..lookup import pick_route, route_options
from ..regions import normalize
from ..search import RouteChoice, choice_of, return_route
from ..services import RoutePage
from ..ui import LiveView, Pages, Rider, UserError, open_below
from . import stops, timetables
from .forms import SearchForm, in_city

PER_PAGE = 20


class RouteBrowser(LiveView):
    """One message for a whole lookup: pages, directions, sibling routes, or another route altogether."""

    def __init__(self, rider: Rider, page: RoutePage, *, pathid: int | None = None, stopid: str | None = None) -> None:
        super().__init__(rider)
        self.pages = Pages(PER_PAGE)
        self.open(page, pathid=pathid, stopid=stopid)

    def open(self, page: RoutePage, *, pathid: int | None = None, stopid: str | None = None) -> None:
        if not page.route.paths:
            raise UserError("error.route_not_found")
        self.route, self.related, self.alerts = page.route, page.related, page.alerts
        self.loaded_at = time.monotonic()
        self.pathid = pathid
        self.mark(stopid)
        self.bot.recent.add_route(self.owner_id, choice_of(page.route))

    def mark(self, stopid: str | None) -> None:
        """Highlight a stop and turn to its page."""
        self.stopid = stopid
        self.pages.index = page_of_stop(self.path, stopid, PER_PAGE)

    @property
    def path(self) -> RoutePath:
        path = self.route.path(self.pathid) if self.pathid is not None else None
        return path or self.route.paths[0]

    async def load(self, *, force: bool = False) -> None:
        routeid = self.route.routeid
        route = await self.transit.load_route(routeid, force=force)
        if self.route.routeid == routeid:
            self.route = route

    def render(self) -> dict[str, Any]:
        language, path = self.language, self.path
        rows = self.pages.of(path.stops)
        app_base = self.bot.config.app_link_base
        self.clear_items()
        # Values name the route and direction, as the menu may be on a screen that has not caught up,
        # and the position: a loop visits a stop twice, and Discord wants distinct values.
        self.add_select("stop", self._on_stop, t(language, "bus.select_stop"), [
            discord.SelectOption(
                label=truncate(f"{row.seq}. {row.title(language)}", 100),
                value=f"{self.route.routeid}|{path.pathid}|{row.seq}|{row.stopid}",
                description=truncate(format_eta(language, row.eta, row.message, row.arriving), 100),
                emoji="🚌" if row.plates else None,
            )
            for row in rows
        ], row=0)
        self.add_select("related", self._open_related, t(language, "bus.related", count=len(self.related)),
                        route_options(self.related, language), row=1)
        self.pages.add_buttons(self, path.stops, self.redraw, row=2)
        if len(self.route.paths) > 1 or self._return_route() is not None:
            self.add_button("switch", self._on_switch, t(language, "common.switch_direction"), emoji="🔁", row=2)
        self.add_refresh_buttons(row=2)
        self.add_button("timetable", self._on_timetable, t(language, "schedule.button"), emoji="🕒", row=3)
        self.add_button("search", self._on_search, t(language, "bus.another_route"), emoji="🔍", row=3)
        self.add_link(t(language, "common.open_app"),
                      applinks.route_url(app_base, self.route.routeid, pathid=path.pathid, stopid=self.stopid), row=3)
        embed = route_embed(language, self.route, path, rows, app_base=app_base, stopid=self.stopid, alerts=self.alerts,
                            page=self.pages.label(language, path.stops))
        return {"content": None, "embed": embed, "view": self}

    async def _on_stop(self, interaction: discord.Interaction, value: str) -> None:
        routeid, path, _, stopid = value.split("|", 3)
        pathid = int(path)
        if (self.route.routeid, self.path.pathid) == (routeid, pathid):
            self.stopid = stopid
        await self.redraw(interaction)  # Also resets the menu, so the same stop can be picked again.
        route = self.route if self.route.routeid == routeid else await self.transit.load_route(routeid)
        await stops.StopCard(self.rider, route, pathid, stopid).send(interaction)

    async def _on_timetable(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, timetables.open_timetable(self.rider, self.route.routeid, pathid=self.path.pathid))

    # --- moving to another direction or route -----------------------------------------------

    def _return_route(self) -> RouteChoice | None:
        return return_route(choice_of(self.route), self.related)

    async def _on_switch(self, interaction: discord.Interaction) -> None:
        other = self._return_route()
        if other is not None:
            await self._open_related(interaction, other.routeid)
            return
        name = self._marked_name()
        position = self.route.paths.index(self.path)
        self.pathid = self.route.paths[(position + 1) % len(self.route.paths)].pathid
        self.mark(self._stop_named(name))
        await self.redraw(interaction)

    async def _open_related(self, interaction: discord.Interaction, routeid: str) -> None:
        await interaction.response.defer()
        name = self._marked_name()
        self.open(await self.transit.route_page(routeid), pathid=self.path.pathid)
        self.mark(self._stop_named(name))
        await self.show(interaction)

    # The same place has another stop ID in the other direction and on other routes.

    def _marked_name(self) -> str | None:
        return next((normalize(row.name) for row in self.path.stops if row.stopid == self.stopid), None)

    def _stop_named(self, name: str | None) -> str | None:
        return next((row.stopid for row in self.path.stops if name and normalize(row.name) == name), None)

    async def _on_search(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(route_form(self.language, self._search))

    async def _search(self, interaction: discord.Interaction, texts: list[str], city: str | None) -> None:
        await interaction.response.defer()
        self.step_aside()
        try:
            routeid = await pick_route(self.rider, interaction, in_city(texts[0], city))
            if routeid is not None:
                self.open(await self.transit.route_page(routeid))
        finally:
            await self.show(interaction)


def route_form(language: str, submit: Any) -> SearchForm:
    return SearchForm(language, t(language, "search.route_title"),
                      [(t(language, "search.route"), t(language, "search.route_hint"))], submit)


async def open_route(rider: Rider, routeid: str, *, pathid: int | None = None, stopid: str | None = None) -> RouteBrowser:
    return RouteBrowser(rider, await rider.transit.route_page(routeid), pathid=pathid, stopid=stopid)
