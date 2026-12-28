"""A stop: one route's buses there, every route there, or the routes from it to another."""

from __future__ import annotations

import re
import time
from typing import Any

import discord

from .. import applinks
from ..embeds import board_title, calls_embed, stop_card_embed
from ..formatting import RoutePath, RouteView, StopRow, format_eta, local_name, truncate
from ..i18n import t
from ..lookup import pick_place
from ..regions import normalize, region_name, without_city
from ..search import StopPlace, parse_stop_value
from ..services import Calls, StopBoardData
from ..ui import LiveView, Pages, Rider, UserError, ask, language_of, open_below, reply_error
from . import bikes, reminders, routes
from .forms import SearchForm, Submit, in_city

PER_PAGE = 20


class StopCard(LiveView):
    """One stop of one route: when the next buses come, and what to do about it."""

    def __init__(self, rider: Rider, route: RouteView, pathid: int, stopid: str, *, dest_stopid: str | None = None) -> None:
        super().__init__(rider)
        self.pathid = pathid
        self.stopid = stopid
        self.dest_stopid = dest_stopid
        self._use(route)

    def _use(self, route: RouteView) -> None:
        path = route.path(self.pathid)
        # A loop calls at its terminal twice: board on the first visit, and get off at the first stop after that.
        row = next((row for row in path.stops if row.stopid == self.stopid), None) if path else None
        if path is None or row is None:
            raise UserError("error.stop_not_found")
        self.route: RouteView = route
        self.path: RoutePath = path
        self.row: StopRow = row
        self.ahead = path.stops[path.stops.index(row) + 1:]
        self.dest: StopRow | None = next((stop for stop in self.ahead if stop.stopid == self.dest_stopid), None)

    async def load(self, *, force: bool = False) -> None:
        self._use(await self.transit.load_route(self.route.routeid, force=force))

    def render(self) -> dict[str, Any]:
        language, app_base = self.language, self.bot.config.app_link_base
        self.clear_items()
        if self.bot.api.has_service_token:
            self.add_button("remind", self._on_remind, t(language, "stop.remind"), emoji="🔔", row=0,
                            style=discord.ButtonStyle.primary)
            self.add_button("track", self._on_track, t(language, "stop.track"), emoji="📱", row=0)
        if self.row.lat and self.row.lon:
            self.add_button("bikes", self._on_bikes, t(language, "bike.nearby"), emoji="🚲", row=0)
        self.add_button("route", self._on_route, t(language, "stop.whole_route"), emoji="🗺️", row=1)
        self.add_button("board", self._on_board, t(language, "stop.other_routes"), emoji="🚏", row=1)
        self.add_link(t(language, "common.open_app"),
                      applinks.route_url(app_base, self.route.routeid, pathid=self.pathid, stopid=self.stopid,
                                         dest_stopid=self.dest_stopid), row=1)
        self.add_refresh_buttons(row=2)
        return {"content": None, "view": self,
                "embed": stop_card_embed(language, self.route, self.path, self.row, dest=self.dest, app_base=app_base)}

    @property
    def place(self) -> StopPlace:
        return StopPlace(self.row.name, self.route.region, self.row.name_en, self.row.lat, self.row.lon)

    async def _on_remind(self, interaction: discord.Interaction) -> None:
        await self.transit.check_account()
        stop = {"routeid": self.route.routeid, "pathid": self.pathid, "stopid": self.stopid}
        await interaction.response.send_modal(
            reminders.ReminderForm(self.rider, stop=stop, name=f"{self.route.name} {self.row.name}")
        )

    async def _on_track(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.transit.check_account()
        dest = self.dest_stopid or await self._ask_destination(interaction)
        if dest is not None:
            trip = {"routeid": self.route.routeid, "pathid": self.pathid, "board_stopid": self.stopid, "dest_stopid": dest}
            await self.bot.get_cog("TripsCog").start(interaction, self.language, trip)  # type: ignore[union-attr]

    async def _ask_destination(self, interaction: discord.Interaction) -> str | None:
        ahead = {row.stopid: row for row in self.ahead if row.stopid != self.stopid}
        if not ahead:
            raise UserError("track.bad_order")
        return await ask(
            self.rider, interaction, t(self.language, "pick.dest", stop=self.row.title(self.language)),
            [
                discord.SelectOption(label=truncate(f"{row.seq}. {row.title(self.language)}", 100), value=stopid)
                for stopid, row in ahead.items()
            ],
            placeholder=t(self.language, "pick.stop_hint"),
        )

    async def _on_bikes(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, bikes.open_nearby(self.rider, self.place))

    async def _on_route(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, routes.open_route(self.rider, self.route.routeid, pathid=self.pathid, stopid=self.stopid))

    async def _on_board(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, open_board(self.rider, self.place))


async def open_card(rider: Rider, routeid: str, pathid: int, stopid: str, *, dest_stopid: str | None = None) -> StopCard:
    return StopCard(rider, await rider.transit.load_route(routeid), pathid, stopid, dest_stopid=dest_stopid)


class StopNowButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"stop:(?P<routeid>[^:]+):(?P<pathid>\d+):(?P<stopid>.+)"):
    """Opens a stop's card from a message without a view, such as a reminder.

    The button itself says which stop, so it works for as long as the message
    exists, bot restarts included.
    """

    def __init__(self, language: str, routeid: str, pathid: int, stopid: str) -> None:
        super().__init__(discord.ui.Button(label=t(language, "stop.now"), emoji="🔄",
                                           custom_id=f"stop:{routeid}:{pathid}:{stopid}"))
        self.stop = (routeid, pathid, stopid)

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any],
                             match: re.Match[str]) -> StopNowButton:
        return cls(language_of(interaction), match["routeid"], int(match["pathid"]), match["stopid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await open_below(interaction, open_card(Rider.of(interaction), *self.stop))
        except Exception as exc:  # noqa: BLE001 - discord.py would only log it
            await reply_error(interaction, exc)


class CallsBoard(LiveView):
    """Buses calling somewhere, soonest first. Picking one opens its card."""

    NOTE = ""  # a string key for the footer

    def __init__(self, rider: Rider, data: Calls) -> None:
        super().__init__(rider)
        self.data = data
        self.pages = Pages(PER_PAGE)
        self.filter = ""

    def title(self) -> str:
        raise NotImplementedError

    def add_actions(self, row: int) -> None:
        """Buttons next to the refresh ones."""

    def replace(self, data: Calls) -> None:
        """Another lookup altogether."""
        self.data = data
        self.loaded_at = time.monotonic()
        self.filter, self.pages.index = "", 0

    def render(self) -> dict[str, Any]:
        language, needle = self.language, normalize(self.filter)
        matching = [call for call in self.data.calls if needle in normalize(f"{call.route.name} {call.route.name_en}")]
        shown = self.pages.of(matching)
        self.clear_items()
        self.add_select("call", self._on_call, t(language, "bus.select_route"), [
            discord.SelectOption(
                label=truncate(f"{call.route.title(language)} {call.route.where(language)}".rstrip(), 100),
                # Not a position: a live update may reorder the list while the menu is open.
                value=f"{call.routeid}|{call.pathid}|{call.stopid}|{call.dest_stopid or ''}",
                description=truncate(" ・ ".join((
                    format_eta(language, call.eta, call.message, call.arriving),
                    local_name(language, call.stop_name, call.stop_name_en),
                )), 100),
            )
            for call in shown
        ], row=0)
        self.pages.add_buttons(self, matching, self.redraw, row=1)
        if len(self.data.calls) > PER_PAGE:
            self.add_button("filter", self._on_filter, t(language, "bus.filter"), emoji="🔎", row=1)
        self.add_refresh_buttons(row=2)
        self.add_actions(row=2)
        notes = [
            t(language, "bus.filtered", query=self.filter) if needle else "",
            t(language, "bus.route_count", count=len(matching)),
            self.pages.label(language, matching) if len(matching) > PER_PAGE else "",
            t(language, "bus.partial") if self.data.partial else "",
            "" if self.data.realtime else t(language, "bus.no_realtime"),
            t(language, self.NOTE) if self.NOTE else "",
        ]
        embed = calls_embed(language, self.title(), shown, notes=notes, with_stop=self.only_name("stop") is None,
                            with_dest=self.only_name("dest") is None)
        return {"content": None, "embed": embed, "view": self}

    def only_name(self, end: str) -> str | None:
        """The stop every route calls at (``end``: "stop", or "dest" where they go), or None if that differs."""
        names = {
            normalize(getattr(call, f"{end}_name")): local_name(
                self.language, getattr(call, f"{end}_name"), getattr(call, f"{end}_name_en"))
            for call in self.data.calls
        }
        return next(iter(names.values())) if len(names) == 1 else None

    async def _on_call(self, interaction: discord.Interaction, value: str) -> None:
        await self.show(interaction)  # Resets the menu, so the same route can be picked again.
        routeid, pathid, stopid, dest = value.split("|")
        await (await open_card(self.rider, routeid, int(pathid), stopid, dest_stopid=dest or None)).send(interaction)

    async def _on_filter(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(SearchForm(
            self.language, t(self.language, "bus.filter"),
            [(t(self.language, "search.route"), t(self.language, "bus.filter_hint"))], self._filter,
            cities=(), text_required=False,
        ))

    async def _filter(self, interaction: discord.Interaction, texts: list[str], city: str | None) -> None:
        self.filter, self.pages.index = texts[0], 0
        await self.redraw(interaction)


class StopBoard(CallsBoard):
    """Every route at a stop."""

    data: StopBoardData

    def __init__(self, rider: Rider, data: StopBoardData) -> None:
        super().__init__(rider, data)
        self.bot.recent.add_stop(self.owner_id, data.place)

    async def load(self, *, force: bool = False) -> None:
        place = self.data.place
        data = await self.transit.stop_board(place)
        if self.data.place.value == place.value:
            self.data = data

    def title(self) -> str:
        return board_title(self.language, self.data)

    def add_actions(self, row: int) -> None:
        if self.data.place.lat and self.data.place.lon:
            self.add_button("bikes", self._on_bikes, t(self.language, "bike.nearby"), emoji="🚲", row=row)
        self.add_button("search", self._on_search, t(self.language, "bus.another_stop"), emoji="🔍", row=row)

    async def _on_bikes(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, bikes.open_nearby(self.rider, self.data.place))

    async def _on_search(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(stop_form(self.language, self._search))

    async def _search(self, interaction: discord.Interaction, texts: list[str], city: str | None) -> None:
        await interaction.response.defer()
        self.step_aside()
        try:
            place = await pick_place(self.rider, interaction, in_city(texts[0], city))
            if place is not None:
                self.replace(await self.transit.stop_board(place))
                self.bot.recent.add_stop(self.owner_id, self.data.place)
        finally:
            await self.show(interaction)


def stop_form(language: str, submit: Submit) -> SearchForm:
    return SearchForm(language, t(language, "search.stop_title"),
                      [(t(language, "search.stop"), t(language, "search.stop_hint"))], submit)


async def open_board(rider: Rider, place: StopPlace) -> StopBoard:
    data = await rider.transit.stop_board(place)
    if not data.calls:
        raise UserError("search.no_stop", query=place.name)
    return StopBoard(rider, data)


class DirectBoard(CallsBoard):
    """Routes from one stop to another without changing.

    The ends and the city are as for :meth:`TransitData.direct`.
    """

    NOTE = "between.direct_only"

    def __init__(self, rider: Rider, origin: str, dest: str, city: str, data: Calls) -> None:
        super().__init__(rider, data)
        self.origin, self.dest, self.city = origin, dest, city

    async def load(self, *, force: bool = False) -> None:
        ends = self.origin, self.dest
        data = await self.transit.direct(*ends, self.city)
        if (self.origin, self.dest) == ends:
            self.data = data

    def title(self) -> str:
        origin, dest = self.only_name("stop") or _end_name(self.origin), self.only_name("dest") or _end_name(self.dest)
        return f"{origin} → {dest}｜{region_name(self.city, self.language)}"

    def add_actions(self, row: int) -> None:
        self.add_button("swap", self._on_swap, t(self.language, "between.swap"), emoji="🔃", row=row)

    async def _on_swap(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        origin, dest = self.dest, self.origin
        self.replace(await _find_direct(self.rider, origin, dest, self.city))
        self.origin, self.dest = origin, dest  # Not swapped here: pressed twice, that would undo it.
        await self.show(interaction)


def _end_name(end: str) -> str:
    region, name = parse_stop_value(end)
    return name if region else without_city(name)


async def _find_direct(rider: Rider, origin: str, dest: str, city: str) -> Calls:
    data = await rider.transit.direct(origin, dest, city)
    if not data.calls:
        raise UserError("between.none", origin=_end_name(origin), dest=_end_name(dest), city=region_name(city, rider.language))
    return data


async def open_direct(rider: Rider, origin: str, dest: str, city: str) -> DirectBoard:
    return DirectBoard(rider, origin, dest, city, await _find_direct(rider, origin, dest, city))
