"""A route's scheduled departures, operators and service alerts."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

import discord

from .. import applinks
from ..embeds import timetable_embed
from ..formatting import TAIPEI, RouteView, day_label
from ..i18n import t
from ..services import within
from ..timetable import day_schedule, is_holiday
from ..ui import OwnerView, Rider, UserError

DAYS_AHEAD = 7


class TimetableView(OwnerView):
    def __init__(self, rider: Rider, route: RouteView, entries: list[dict[str, Any]], *, calendar: dict[date, bool],
                 operators: list[dict[str, Any]], alerts: list[dict[str, Any]], pathid: int | None = None) -> None:
        super().__init__(rider.id)
        if not route.paths:
            raise UserError("error.route_not_found")
        self.rider = rider
        self.language = rider.language
        self.route = route
        self.entries = entries
        self.calendar = calendar
        self.operators = operators
        self.alerts = alerts
        self.path = (route.path(pathid) if pathid is not None else None) or route.paths[0]
        self.day = datetime.now(TAIPEI).date()

    def render(self) -> dict[str, Any]:
        language, now = self.language, datetime.now(TAIPEI)
        app_base = self.rider.bot.config.app_link_base
        self.clear_items()
        days = [now.date() + timedelta(days=offset) for offset in range(DAYS_AHEAD)]
        if self.entries:
            self.add_select("day", self._on_day, t(language, "schedule.pick_day"), [
                discord.SelectOption(label=day_label(language, day, holiday=is_holiday(day, self.calendar)),
                                     value=day.isoformat(), default=day == self.day)
                for day in days
            ], row=0)
        if len(self.route.paths) > 1:
            self.add_button("switch", self._on_switch, t(language, "common.switch_direction"), emoji="🔁", row=1)
        self.add_link(t(language, "common.open_app"),
                      applinks.route_url(app_base, self.route.routeid, pathid=self.path.pathid), row=1)
        embed = timetable_embed(
            language, self.route, self.path, day_schedule(self.entries, self.path.pathid, self.day, self.calendar),
            day=day_label(language, self.day, holiday=is_holiday(self.day, self.calendar)),
            clock=now.strftime("%H:%M") if self.day == now.date() else None,
            operators=self.operators, alerts=self.alerts, app_base=app_base,
        )
        return {"content": None, "embed": embed, "view": self}

    async def _on_day(self, interaction: discord.Interaction, value: str) -> None:
        self.day = date.fromisoformat(value)
        await self.show(interaction)

    async def _on_switch(self, interaction: discord.Interaction) -> None:
        position = self.route.paths.index(self.path)
        self.path = self.route.paths[(position + 1) % len(self.route.paths)]
        await self.show(interaction)


async def open_timetable(rider: Rider, routeid: str, *, pathid: int | None = None) -> TimetableView:
    transit = rider.transit
    year = datetime.now(TAIPEI).year
    route, entries, operators, alerts, *calendars = await asyncio.gather(
        transit.load_route(routeid),
        transit.schedule(routeid),
        within(transit.EXTRAS_WITHIN, transit.operators(routeid), []),
        within(transit.EXTRAS_WITHIN, transit.alerts(routeid), []),
        # Both years in the last week of December.
        *(within(transit.EXTRAS_WITHIN, transit.holidays(when), {})
          for when in sorted({year, (datetime.now(TAIPEI) + timedelta(days=DAYS_AHEAD)).year})),
    )
    calendar = {day: off for known in calendars for day, off in known.items()}
    return TimetableView(rider, route, entries, calendar=calendar, operators=operators, alerts=alerts, pathid=pathid)
