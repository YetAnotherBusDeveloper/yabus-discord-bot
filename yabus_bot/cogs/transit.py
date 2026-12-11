"""/bus route, /bus stop, /bus favorites and /youbike."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from .. import applinks
from ..busapi import BusAPIError
from ..embeds import bike_embed, favorites_embed, route_embed, stop_detail_embed, stop_results_embed
from ..formatting import (
    RouteView,
    bike_matches,
    bucket_estimate,
    build_route_view,
    format_eta,
    page_count,
    page_of_stop,
    truncate,
)
from ..i18n import t
from ..services import route_choices
from ..ui import OwnerView, language_of, link_button, reply_error

if TYPE_CHECKING:
    from ..bot import YABusBot

log = logging.getLogger(__name__)

PER_PAGE = 20
_CITY_STOP = re.compile(r"^([A-Z]{3}):(.+)$")


async def load_route(bot: YABusBot, routeid: str, *, force: bool = False) -> tuple[RouteView, dict[str, Any] | None]:
    static = await bot.transit.route_static(routeid)
    snapshot: dict[str, Any] | None
    try:
        snapshot = await bot.transit.route_realtime(static.get("routeid") or routeid, force=force)
    except BusAPIError as exc:
        if exc.status == 404 or exc.is_rate_limited:
            raise
        # Static stops are still useful without realtime data.
        log.info("realtime unavailable for %s: %s", routeid, exc)
        snapshot = None
    return build_route_view(static, snapshot), snapshot


class RouteBrowser(OwnerView):
    """Paged route view: direction switch, paging, refresh, stop details."""

    def __init__(self, bot: YABusBot, owner_id: int, language: str, view: RouteView, snapshot: dict[str, Any] | None,
                 *, pathid: int, page: int = 0, highlight: str | None = None) -> None:
        super().__init__(owner_id)
        self.bot = bot
        self.language = language
        self.route = view
        self.snapshot = snapshot
        self.pathid = pathid
        self.page = page
        self.highlight = highlight
        self._build()

    @property
    def current_path(self):
        return self.route.path(self.pathid) or self.route.paths[0]

    def embed(self) -> discord.Embed:
        return route_embed(self.language, self.route, pathid=self.pathid, page=self.page, per_page=PER_PAGE,
                           app_base=self.bot.config.app_link_base, highlight_stopid=self.highlight)

    def _build(self) -> None:
        self.clear_items()
        path = self.current_path
        pages = page_count(len(path.stops), PER_PAGE)
        start = self.page * PER_PAGE
        options = [
            discord.SelectOption(label=truncate(f"{row.seq}. {row.name}", 100), value=row.stopid,
                                 description=truncate(format_eta(self.language, row.eta, row.message, row.arriving), 100))
            for row in path.stops[start:start + PER_PAGE]
        ]
        if options:
            select = discord.ui.Select(placeholder=t(self.language, "bus.select_stop"), options=options[:25], row=0)
            select.callback = self._on_select  # type: ignore[method-assign]
            self.add_item(select)
        prev_button = discord.ui.Button(emoji="◀️", label=t(self.language, "common.prev"), row=1, disabled=self.page <= 0)
        prev_button.callback = self._on_prev  # type: ignore[method-assign]
        next_button = discord.ui.Button(emoji="▶️", label=t(self.language, "common.next"), row=1, disabled=self.page >= pages - 1)
        next_button.callback = self._on_next  # type: ignore[method-assign]
        refresh = discord.ui.Button(emoji="🔄", label=t(self.language, "common.refresh"), row=1,
                                    style=discord.ButtonStyle.primary)
        refresh.callback = self._on_refresh  # type: ignore[method-assign]
        self.add_item(prev_button)
        self.add_item(next_button)
        self.add_item(refresh)
        if len(self.route.paths) > 1:
            switch = discord.ui.Button(emoji="🔁", label=t(self.language, "common.switch_direction"), row=2)
            switch.callback = self._on_switch  # type: ignore[method-assign]
            self.add_item(switch)
        link = link_button(
            t(self.language, "common.open_app"),
            applinks.route_url(self.bot.config.app_link_base, self.route.routeid, pathid=path.pathid, stopid=self.highlight),
        )
        if link is not None:
            link.row = 2
            self.add_item(link)

    async def _update(self, interaction: discord.Interaction) -> None:
        self._build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        self.page = max(0, self.page - 1)
        await self._update(interaction)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        self.page = min(page_count(len(self.current_path.stops), PER_PAGE) - 1, self.page + 1)
        await self._update(interaction)

    async def _on_switch(self, interaction: discord.Interaction) -> None:
        ids = [path.pathid for path in self.route.paths]
        self.pathid = ids[(ids.index(self.current_path.pathid) + 1) % len(ids)]
        self.page = page_of_stop(self.current_path, self.highlight, PER_PAGE) if self.highlight else 0
        await self._update(interaction)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        self.route, self.snapshot = await load_route(self.bot, self.route.routeid, force=True)
        await self._update(interaction)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        stopid = interaction.data.get("values", [None])[0] if interaction.data else None  # type: ignore[union-attr]
        if not stopid:
            return
        self.highlight = stopid
        embed = stop_detail_embed(self.language, self.route, pathid=self.current_path.pathid, stopid=stopid,
                                  snapshot=self.snapshot, app_base=self.bot.config.app_link_base)
        view = discord.ui.View()
        button = link_button(t(self.language, "common.open_app"), embed.url)
        if button is not None:
            view.add_item(button)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        # Highlight the chosen stop on the shared message as well.
        self._build()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                pass


class StopResultsView(OwnerView):
    def __init__(self, bot: YABusBot, owner_id: int, language: str, rows: list[dict[str, Any]]) -> None:
        super().__init__(owner_id)
        self.bot = bot
        self.language = language
        options = []
        for row in rows[:25]:
            label = truncate(f"{row['route_name']} → {row['path_name']}", 100)
            value = f"{row['routeid']}|{row['pathid']}|{row['stopid']}"
            options.append(discord.SelectOption(label=label, value=value[:100],
                                                description=truncate(row["stop_name"], 100)))
        if options:
            select = discord.ui.Select(placeholder=t(language, "bus.select_stop"), options=options)
            select.callback = self._on_select  # type: ignore[method-assign]
            self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        value = interaction.data.get("values", [""])[0] if interaction.data else ""  # type: ignore[union-attr]
        routeid, pathid, stopid = value.split("|", 2)
        await interaction.response.defer(ephemeral=True, thinking=True)
        route, snapshot = await load_route(self.bot, routeid)
        path = route.path(int(pathid))
        page = page_of_stop(path, stopid, PER_PAGE) if path else 0
        browser = RouteBrowser(self.bot, interaction.user.id, self.language, route, snapshot,
                               pathid=int(pathid), page=page, highlight=stopid)
        browser.message = await interaction.followup.send(embed=browser.embed(), view=browser, ephemeral=True, wait=True)


class TransitCog(commands.GroupCog, group_name="bus", group_description="Bus routes, stops and realtime arrivals"):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot
        super().__init__()

    # --- /bus route -------------------------------------------------------------------

    @app_commands.command(name="route", description="Realtime arrivals along a route")
    @app_commands.describe(route="Route name or number", direction="Direction", stop="Stop name")
    async def route(self, interaction: discord.Interaction, route: str, direction: int | None = None,
                    stop: str | None = None) -> None:
        language = language_of(interaction)
        await interaction.response.defer(thinking=True)
        try:
            view, snapshot = await load_route(self.bot, route.strip())
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        if not view.paths:
            await interaction.followup.send(t(language, "error.route_not_found"), ephemeral=True)
            return
        pathid = direction if direction is not None and view.path(direction) else view.paths[0].pathid
        if stop and direction is None:
            # A stop was picked without a direction: use the direction that has it.
            for path in view.paths:
                if any(row.stopid == stop for row in path.stops):
                    pathid = path.pathid
                    break
        path = view.path(pathid)
        page = page_of_stop(path, stop, PER_PAGE) if stop and path else 0
        browser = RouteBrowser(self.bot, interaction.user.id, language, view, snapshot,
                               pathid=pathid, page=page, highlight=stop)
        browser.message = await interaction.followup.send(embed=browser.embed(), view=browser, wait=True)

    @route.autocomplete("route")
    async def route_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await route_autocomplete_choices(self.bot, current)

    @route.autocomplete("direction")
    async def direction_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
        return await direction_choices(self.bot, getattr(interaction.namespace, "route", None), current)

    @route.autocomplete("stop")
    async def stop_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        routeid = getattr(interaction.namespace, "route", None)
        direction = getattr(interaction.namespace, "direction", None)
        choices = await stop_choices(self.bot, routeid, current, pathid=direction, encode_path=False)
        return choices

    # --- /bus stop --------------------------------------------------------------------

    @app_commands.command(name="stop", description="Arrivals at a stop for every route that serves it")
    @app_commands.describe(name="Stop name")
    async def stop(self, interaction: discord.Interaction, name: str) -> None:
        language = language_of(interaction)
        await interaction.response.defer(thinking=True)
        city = None
        query = name.strip()
        match = _CITY_STOP.match(query)
        if match:
            city, query = match.group(1), match.group(2)
        try:
            rows = await self.bot.transit.search_stops(query)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        if city:
            rows = [row for row in rows if (row.get("city_code") or str(row.get("routeid"))[:3]) == city]
        exact = [row for row in rows if row.get("stop_name") == query]
        rows = exact or rows
        seen: set[tuple[str, int]] = set()
        picked = []
        for row in rows:
            key = (str(row["routeid"]), int(row["pathid"]))
            if key not in seen:
                seen.add(key)
                picked.append(row)
        picked = picked[:25]
        try:
            snapshots = await self.bot.transit.batch_realtime([str(row["routeid"]) for row in picked])
        except BusAPIError:
            snapshots = {}
        results = []
        for row in picked:
            eta, arriving, message = None, False, ""
            snapshot = snapshots.get(str(row["routeid"]))
            for path in (snapshot or {}).get("paths") or []:
                if path.get("pathid") != row["pathid"]:
                    continue
                for bucket in path.get("stops") or []:
                    if str(bucket.get("stopid")) == str(row["stopid"]):
                        eta, arriving = bucket_estimate(bucket, reference_at=snapshot.get("eta_reference_at"))
                        message = bucket.get("message") or ""
            results.append({**row, "eta": eta, "arriving": arriving, "message": message})
        results.sort(key=lambda row: (row["eta"] is None, row["eta"] if row["eta"] is not None else 0, row["route_name"]))
        embed = stop_results_embed(language, query, results)
        view = StopResultsView(self.bot, interaction.user.id, language, results) if results else None
        message = await interaction.followup.send(embed=embed, view=view or discord.utils.MISSING, wait=True)
        if view is not None:
            view.message = message

    @stop.autocomplete("name")
    async def stop_name_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        if not current.strip():
            return []
        try:
            rows = await self.bot.transit.search_stops(current)
        except BusAPIError:
            return []
        seen: set[str] = set()
        choices = []
        for row in rows:
            city = row.get("city_code") or str(row.get("routeid"))[:3]
            value = f"{city}:{row.get('stop_name')}"
            if value in seen:
                continue
            seen.add(value)
            choices.append(app_commands.Choice(name=truncate(f"{row.get('stop_name')}［{city}］", 100), value=value[:100]))
            if len(choices) >= 25:
                break
        return choices

    # --- /bus favorites ----------------------------------------------------------------

    @app_commands.command(name="favorites", description="Your YABus cloud favorites with arrivals")
    async def favorites(self, interaction: discord.Interaction) -> None:
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            document = await self.bot.api.favorites(interaction.user.id)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        groups = document.get("groups") or {}
        items: list[tuple[str, dict[str, Any]]] = [
            (str(name), item) for name, entries in groups.items() for item in (entries or []) if isinstance(item, dict)
        ]
        routeids = [str(item.get("routeId")) for _, item in items if item.get("type", "boarding") == "boarding" and item.get("routeId")]
        try:
            snapshots = await self.bot.transit.batch_realtime(routeids) if routeids else {}
        except BusAPIError:
            snapshots = {}
        rendered: dict[str, list[str]] = {}
        shown = 0
        for group, item in items:
            if shown >= 40:
                break
            line = favorite_line(language, item, snapshots, self.bot.config.app_link_base)
            if line:
                rendered.setdefault(group, []).append(line)
                shown += 1
        embed = favorites_embed(language, list(rendered.items()), more=max(0, len(items) - shown))
        await interaction.followup.send(embed=embed, ephemeral=True)


def favorite_line(language: str, item: dict[str, Any], snapshots: dict[str, Any], app_base: str) -> str | None:
    item_type = item.get("type", "boarding")
    routeid = item.get("routeId")
    if item_type == "route" and routeid:
        url = applinks.route_url(app_base, str(routeid))
        return f"🚌 [{item.get('routeName') or routeid}]({url})"
    if item_type == "station":
        return f"🚏 {item.get('stationName') or item.get('stationId')}"
    if item_type == "boarding" and routeid:
        pathid = int(item.get("pathId") or 0)
        app_stop = item.get("stopId")
        raw_stop = item.get("rawStopId")
        eta_text = t(language, "eta.unknown")
        snapshot = snapshots.get(str(routeid))
        for path in (snapshot or {}).get("paths") or []:
            if path.get("pathid") != pathid:
                continue
            for bucket in path.get("stops") or []:
                stopid = str(bucket.get("stopid"))
                if (raw_stop and stopid == str(raw_stop)) or (app_stop is not None and applinks.stop_id(stopid) == int(app_stop)):
                    seconds, arriving = bucket_estimate(bucket, reference_at=snapshot.get("eta_reference_at"))
                    eta_text = format_eta(language, seconds, bucket.get("message") or "", arriving)
        url = applinks.route_url(app_base, str(routeid), pathid=pathid, stopid=raw_stop or app_stop)
        dest = f" → {item['destinationStopName']}" if item.get("destinationStopName") else ""
        return f"`{eta_text:>6}` [{item.get('routeName') or routeid}]({url}) {item.get('stopName') or ''}{dest}"
    return None


async def route_autocomplete_choices(bot: YABusBot, current: str) -> list[app_commands.Choice[str]]:
    if not current.strip():
        return []
    try:
        rows = await bot.transit.search_routes(current)
    except BusAPIError:
        return []
    return [app_commands.Choice(name=label, value=routeid) for label, routeid in route_choices(rows)]


async def direction_choices(bot: YABusBot, routeid: str | None, current: str) -> list[app_commands.Choice[int]]:
    if not routeid:
        return []
    try:
        static = await bot.transit.route_static(str(routeid))
    except BusAPIError:
        return []
    needle = current.strip().lower()
    return [
        app_commands.Choice(name=truncate(str(path.get("name") or path.get("pathid")), 100), value=int(path.get("pathid") or 0))
        for path in static.get("paths") or []
        if not needle or needle in str(path.get("name") or "").lower()
    ][:25]


async def stop_choices(
    bot: YABusBot,
    routeid: str | None,
    current: str,
    *,
    pathid: int | None = None,
    encode_path: bool = True,
    after: tuple[int, str] | None = None,
) -> list[app_commands.Choice[str]]:
    """Stops of a route for autocomplete.

    With ``encode_path`` the value is ``"{pathid}:{stopid}"`` so a single
    option picks both direction and stop. ``after=(pathid, stopid)`` limits
    the list to stops after that one in the same direction.
    """
    if not routeid:
        return []
    try:
        static = await bot.transit.route_static(str(routeid))
    except BusAPIError:
        return []
    paths = static.get("paths") or []
    multiple = len(paths) > 1
    needle = current.strip().lower()
    choices: list[app_commands.Choice[str]] = []
    for path in paths:
        path_id = int(path.get("pathid") or 0)
        if pathid is not None and path_id != pathid:
            continue
        if after is not None and path_id != after[0]:
            continue
        stops = sorted(path.get("stops") or [], key=lambda stop: int(stop.get("seq") or 0))
        if after is not None:
            index = next((i for i, stop in enumerate(stops) if str(stop.get("stopid")) == after[1]), None)
            stops = stops[index + 1:] if index is not None else stops
        for stop in stops:
            name = str(stop.get("name") or stop.get("stopid"))
            if needle and needle not in name.lower():
                continue
            label = f"{stop.get('seq')}. {name}" + (f"（往 {path.get('name')}）" if multiple and pathid is None else "")
            value = f"{path_id}:{stop.get('stopid')}" if encode_path else str(stop.get("stopid"))
            choices.append(app_commands.Choice(name=truncate(label, 100), value=value[:100]))
            if len(choices) >= 25:
                return choices
    return choices


def parse_path_stop(value: str | None) -> tuple[int, str] | None:
    if not value or ":" not in value:
        return None
    pathid, stopid = value.split(":", 1)
    try:
        return int(pathid), stopid
    except ValueError:
        return None


class YouBikeCog(commands.Cog):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot

    @app_commands.command(name="youbike", description="YouBike station availability")
    @app_commands.describe(city="City", query="Station name or address keyword")
    async def youbike(self, interaction: discord.Interaction, city: str, query: str) -> None:
        language = language_of(interaction)
        await interaction.response.defer(thinking=True)
        try:
            stations = await self.bot.transit.bike_stations(city)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        await interaction.followup.send(embed=bike_embed(language, query, bike_matches(stations, query)))

    @youbike.autocomplete("city")
    async def city_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        try:
            cities = await self.bot.transit.bike_cities()
        except BusAPIError:
            return []
        needle = current.strip().lower()
        return [
            app_commands.Choice(name=f"{city.get('name')}（{city.get('city')}）", value=str(city.get("city")))
            for city in cities
            if not needle or needle in str(city.get("name")).lower() or needle in str(city.get("city")).lower()
        ][:25]


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(TransitCog(bot))
    await bot.add_cog(YouBikeCog(bot))
