"""Everything the bot does, without remembering any command."""

from __future__ import annotations

from typing import Any

import discord

from ..formatting import EMBED_COLOR, truncate
from ..i18n import t
from ..lookup import familiar_places, familiar_routes, home_regions, pick_city, pick_place, pick_route
from ..regions import REGIONS
from ..search import StopPlace, parse_stop_value
from ..ui import MAX_OPTIONS, OwnerView, Rider, open_below
from . import bikes, favorites, reminders, routes, stops
from .forms import SearchForm, in_city


class MainMenu(OwnerView):
    """Stays put while everything opened from it appears below."""

    def __init__(self, rider: Rider, familiar: list[discord.SelectOption]) -> None:
        super().__init__(rider.id)
        self.rider = rider
        self.language = rider.language
        self.familiar = familiar

    def render(self) -> dict[str, Any]:
        language = self.language
        self.clear_items()
        self.add_select("familiar", self._on_familiar, t(language, "menu.familiar"), self.familiar, row=0)
        self.add_button("route", self._on_route, t(language, "menu.route"), emoji="🚌", row=1, style=discord.ButtonStyle.primary)
        self.add_button("stop", self._on_stop, t(language, "menu.stop"), emoji="🚏", row=1, style=discord.ButtonStyle.primary)
        self.add_button("between", self._on_between, t(language, "menu.between"), emoji="🔀", row=1,
                        style=discord.ButtonStyle.primary)
        self.add_button("bikes", self._on_bikes, "YouBike", emoji="🚲", row=1, style=discord.ButtonStyle.primary)
        if self.rider.bot.api.has_service_token:
            self.add_button("favorites", self._on_favorites, t(language, "fav.title"), emoji="⭐", row=2)
            self.add_button("reminders", self._on_reminders, t(language, "remind.list_title"), emoji="🔔", row=2)
        if self.rider.bot.recent.routes(self.owner_id) or self.rider.bot.recent.stops(self.owner_id):
            self.add_button("forget", self._on_forget, t(language, "menu.forget"), emoji="🧹", row=2)
        embed = discord.Embed(title=t(language, "menu.title"), description=t(language, "menu.body"), color=EMBED_COLOR)
        return {"content": None, "embed": embed, "view": self}

    async def _on_familiar(self, interaction: discord.Interaction, value: str) -> None:
        await self.show(interaction)  # Resets the menu, so the same entry can be picked again.
        region, name = parse_stop_value(value)
        if region is not None:
            screen: OwnerView = await stops.open_board(self.rider, StopPlace(name, region))
        else:
            screen = await routes.open_route(self.rider, value)
        await screen.send(interaction)

    async def _on_route(self, interaction: discord.Interaction) -> None:
        async def submit(form: discord.Interaction, texts: list[str], city: str | None) -> None:
            await form.response.defer(ephemeral=True, thinking=True)
            routeid = await pick_route(self.rider, form, in_city(texts[0], city))
            if routeid is not None:
                await (await routes.open_route(self.rider, routeid)).show(form)

        await interaction.response.send_modal(routes.route_form(self.language, submit))

    async def _on_stop(self, interaction: discord.Interaction) -> None:
        async def submit(form: discord.Interaction, texts: list[str], city: str | None) -> None:
            await form.response.defer(ephemeral=True, thinking=True)
            place = await pick_place(self.rider, form, in_city(texts[0], city))
            if place is not None:
                await (await stops.open_board(self.rider, place)).show(form)

        await interaction.response.send_modal(stops.stop_form(self.language, submit))

    async def _on_between(self, interaction: discord.Interaction) -> None:
        language = self.language

        async def submit(form: discord.Interaction, texts: list[str], city: str | None) -> None:
            await form.response.defer(ephemeral=True, thinking=True)
            origin, dest = texts
            city = city or await pick_city(self.rider, form, t(language, "between.which_city"), origin, dest)
            if city is not None:
                await (await stops.open_direct(self.rider, origin, dest, city)).show(form)

        await interaction.response.send_modal(SearchForm(language, t(language, "menu.between"), [
            (t(language, "between.origin"), t(language, "between.origin_hint")),
            (t(language, "between.dest"), t(language, "between.dest_hint")),
        ], submit))

    async def _on_bikes(self, interaction: discord.Interaction) -> None:
        async def submit(form: discord.Interaction, texts: list[str], city: str | None) -> None:
            await open_below(form, bikes.open_bikes(self.rider, REGIONS[city or "TPE"].bike_city or "", texts[0]))

        cities = [region.code for region in REGIONS.values() if region.bike_city]
        near = [code for code in await home_regions(self.rider) if code in cities]
        await interaction.response.send_modal(SearchForm(
            self.language, "YouBike", [(t(self.language, "search.bike"), t(self.language, "search.bike_hint"))], submit,
            cities=cities, city_required=True, city=near[0] if near else None,
        ))

    async def _on_favorites(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, favorites.open_favorites(self.rider))

    async def _on_reminders(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, reminders.open_reminders(self.rider))

    async def _on_forget(self, interaction: discord.Interaction) -> None:
        self.rider.bot.recent.forget(self.owner_id)
        await interaction.response.defer()
        self.familiar = await familiar_options(self.rider)
        await self.show(interaction)


async def familiar_options(rider: Rider) -> list[discord.SelectOption]:
    """Routes and stops the rider keeps coming back to: recent ones, then favorites."""
    options = [
        discord.SelectOption(label=truncate(choice.title(rider.language), 100), value=choice.routeid, emoji=emoji,
                             description=truncate(choice.summary(rider.language), 100) or None)
        for emoji, choice in await familiar_routes(rider)
    ]
    places = [
        discord.SelectOption(label=truncate(f"🚏 {place.label(rider.language)}", 100), value=place.value, emoji=emoji)
        for emoji, place in await familiar_places(rider)
    ]
    # Leave room for some stops however many routes there are.
    return [*options[:MAX_OPTIONS - min(len(places), 10)], *places][:MAX_OPTIONS]


async def open_menu(rider: Rider) -> MainMenu:
    return MainMenu(rider, await familiar_options(rider))
