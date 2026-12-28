"""The form behind every "search" button."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

import discord

from ..i18n import t
from ..regions import REGIONS
from ..ui import OwnerModal

# Called with what was typed in each field, and the chosen city's code.
Submit = Callable[[discord.Interaction, list[str], str | None], Awaitable[None]]


class SearchForm(OwnerModal):
    """Text fields, and optionally a city for those who would rather not type one."""

    def __init__(self, language: str, title: str, fields: Sequence[tuple[str, str]], submit: Submit, *,
                 cities: Iterable[str] = REGIONS, city_required: bool = False, city: str | None = None,
                 text_required: bool = True) -> None:
        super().__init__(title)
        self._submit = submit
        self.texts: list[discord.ui.TextInput[Any]] = [
            discord.ui.TextInput(placeholder=hint[:100], max_length=80, required=text_required) for _, hint in fields
        ]
        for (label, _), item in zip(fields, self.texts, strict=True):
            self.add_item(discord.ui.Label(text=label[:45], component=item))
        options = [
            discord.SelectOption(label=REGIONS[code].name(language), value=code, default=code == city) for code in cities
        ]
        self.city: discord.ui.Select[Any] | None = None
        if options:
            self.city = discord.ui.Select(
                options=options, required=city_required, min_values=int(city_required),
                placeholder=t(language, "search.city" if city_required else "search.any_city"),
            )
            self.add_item(discord.ui.Label(text=t(language, "search.city"), component=self.city))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        city = self.city.values[0] if self.city is not None and self.city.values else None
        await self._submit(interaction, [item.value.strip() for item in self.texts], city)


def in_city(text: str, city: str | None) -> str:
    """Typed text as a query limited to a city, the way someone would type it."""
    return f"{REGIONS[city].zh} {text}" if city else text
