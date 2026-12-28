"""/bus and /youbike: public lookups, plus the rider's favorites.

Each command settles what was picked or typed and then hands over to a screen
in :mod:`yabus_bot.views`. Errors reach the user through ``CommandTree.on_error``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from .. import regions
from ..i18n import t
from ..lookup import (
    as_choices,
    home_regions,
    in_time,
    pick_city,
    pick_place,
    pick_route,
    pick_stop,
    suggest_directions,
    suggest_ends,
    suggest_places,
    suggest_routes,
    suggest_stops,
)
from ..ui import Rider, ask, open_below
from ..views import bikes, favorites, menu, routes, stops, timetables

if TYPE_CHECKING:
    from ..bot import YABusBot

BIKE_REGIONS = [region for region in regions.REGIONS.values() if region.bike_city]
_ROUTE = "Route number or name; add a city to narrow it down: 台中 300"
_STOP = "Stop name; add a city to narrow it down: 台中 市政府"


class TransitCog(commands.GroupCog, group_name="bus", group_description="Bus routes, stops and realtime arrivals"):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(name="route", description="Realtime arrivals along a route")
    @app_commands.describe(route=_ROUTE, direction="Direction", stop="Stop to highlight")
    @app_commands.autocomplete(route=suggest_routes)
    @app_commands.autocomplete(direction=suggest_directions)
    async def route(self, interaction: discord.Interaction, route: str, direction: int | None = None,
                    stop: str | None = None) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(thinking=True)
        routeid = await pick_route(rider, interaction, route)
        if routeid is None:
            return
        browser = await routes.open_route(rider, routeid, pathid=direction)
        if stop:
            # A suggested stop settles the direction, whatever was picked for that before.
            found = await pick_stop(rider, interaction, browser.route, stop, pathid=direction)
            if found is not None:
                browser.pathid, stopid = found
                browser.mark(stopid)
        await browser.show(interaction)

    @route.autocomplete("stop")
    async def stop_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await suggest_stops(interaction, current, pathid=getattr(interaction.namespace, "direction", None))

    @app_commands.command(name="stop", description="Arrivals at a stop for every route that serves it")
    @app_commands.describe(name=_STOP)
    @app_commands.autocomplete(name=suggest_places)
    async def stop(self, interaction: discord.Interaction, name: str) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(thinking=True)
        place = await pick_place(rider, interaction, name)
        if place is not None:
            await (await stops.open_board(rider, place)).show(interaction)

    @app_commands.command(name="between", description="Direct buses from one stop to another")
    @app_commands.rename(origin="from", dest="to")
    @app_commands.describe(origin=_STOP, dest="Stop name, or part of it")
    @app_commands.autocomplete(origin=suggest_ends, dest=suggest_ends)
    async def between(self, interaction: discord.Interaction, origin: str, dest: str) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(thinking=True)
        city = await pick_city(rider, interaction, t(rider.language, "between.which_city"), origin, dest)
        if city is not None:
            await (await stops.open_direct(rider, origin, dest, city)).show(interaction)

    @app_commands.command(name="schedule", description="Scheduled departures, operators and notices of a route")
    @app_commands.describe(route=_ROUTE)
    @app_commands.autocomplete(route=suggest_routes)
    async def schedule(self, interaction: discord.Interaction, route: str) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(thinking=True)
        routeid = await pick_route(rider, interaction, route)
        if routeid is not None:
            await (await timetables.open_timetable(rider, routeid)).show(interaction)

    @app_commands.command(name="favorites", description="Your YABus cloud favorites with arrivals")
    async def favorites(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, favorites.open_favorites(Rider.of(interaction)))

    @app_commands.command(name="menu", description="Look things up with buttons, no typing of commands")
    async def menu(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, menu.open_menu(Rider.of(interaction)))


class YouBikeCog(commands.Cog):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot

    @app_commands.command(name="youbike", description="YouBike station availability")
    @app_commands.describe(query="Station name or address keyword", city="City")
    @app_commands.choices(city=[app_commands.Choice(name=region.en, value=region.bike_city or "") for region in BIKE_REGIONS])
    async def youbike(self, interaction: discord.Interaction, query: str, city: str | None = None) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(thinking=True)
        found, keyword = await _bike_city(rider, query, city)
        if found is None:
            found = await ask(rider, interaction, t(rider.language, "bike.which_city", query=keyword), [
                discord.SelectOption(label=region.name(rider.language), value=region.bike_city or "") for region in BIKE_REGIONS
            ], placeholder=t(rider.language, "pick.city_hint"))
        if found is not None:
            await (await bikes.open_bikes(rider, found, keyword)).show(interaction)

    @youbike.autocomplete("query")
    async def query_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        rider = Rider.of(interaction)

        async def names() -> list[str]:
            city, keyword = await _bike_city(rider, current, getattr(interaction.namespace, "city", None))
            needle = regions.normalize(keyword)
            return [
                station["name_en"] if rider.language == "en" else station["name"]
                for station in (await rider.transit.bike_station_names(city) if city else [])
                if needle in regions.normalize(f"{station['name']} {station['name_en']}")
            ]

        return as_choices((name, name) for name in await in_time(names(), []))


async def _bike_city(rider: Rider, query: str, city: str | None) -> tuple[str | None, str]:
    """The YouBike system to search, from the option, the text ("台北 市政府") or recent lookups."""
    codes, keyword = regions.split_region(query)
    if city is not None:
        return city, keyword
    systems = [regions.REGIONS[code].bike_city for code in (codes or await home_regions(rider))]
    return next((system for system in systems if system), None), keyword


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(TransitCog(bot))
    await bot.add_cog(YouBikeCog(bot))
