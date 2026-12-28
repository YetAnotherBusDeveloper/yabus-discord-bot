"""/remind add | list | delete | toggle — arrival reminders stored in BusAPI.

BusAPI evaluates reminders on its primary and pushes them to the app and/or
to the bot's event outbox (delivered as a DM by :mod:`yabus_bot.events`), so
nothing here runs on a timer and a bot restart loses nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..formatting import build_route_view, reminder_summary
from ..i18n import t
from ..lookup import as_choices, in_time, pick_route, pick_stop, suggest_routes, suggest_stops
from ..ui import Rider, UserError, open_below
from ..views.reminders import CHANNELS, build_schedule, created_text, normalize_time, open_reminders

if TYPE_CHECKING:
    from ..bot import YABusBot


class RemindersCog(commands.GroupCog, group_name="remind", group_description="Arrival reminders"):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(name="add", description="Remind me before a bus reaches a stop")
    @app_commands.describe(
        route="Route number or name; add a city to narrow it down: 台中 300",
        stop="Stop name, or part of it",
        minutes="Minutes before arrival (1-30)",
        when="When: once, every day, weekdays or weekends",
        start="Start time HH:MM (weekly reminders)",
        end="End time HH:MM (weekly reminders)",
        within="Once: watch for the next N minutes (5-180)",
        deliver="Deliver via Discord, the app, or both",
    )
    @app_commands.choices(
        when=[
            app_commands.Choice(name="Once", value="once"),
            app_commands.Choice(name="Every day", value="daily"),
            app_commands.Choice(name="Weekdays", value="weekdays"),
            app_commands.Choice(name="Weekends", value="weekends"),
        ],
        deliver=[
            app_commands.Choice(name="Discord", value="discord"),
            app_commands.Choice(name="App", value="app"),
            app_commands.Choice(name="Discord + App", value="both"),
        ],
    )
    @app_commands.autocomplete(route=suggest_routes)
    async def add(
        self,
        interaction: discord.Interaction,
        route: str,
        stop: str,
        minutes: app_commands.Range[int, 1, 30] = 5,
        when: str = "once",
        start: str | None = None,
        end: str | None = None,
        within: app_commands.Range[int, 5, 180] = 60,
        deliver: str = "discord",
    ) -> None:
        rider = Rider.of(interaction)
        try:
            schedule = build_schedule(when, start=start, end=end, within=within)
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        await interaction.response.defer(ephemeral=True, thinking=True)
        await rider.transit.check_account()
        routeid = await pick_route(rider, interaction, route)
        if routeid is None:
            return
        picked = await pick_stop(rider, interaction, build_route_view(await rider.transit.route_static(routeid), None), stop)
        if picked is None:
            return
        reminder = await self.bot.api.create_reminder(rider.id, {
            "routeid": routeid, "pathid": picked[0], "stopid": picked[1],
            "threshold_minutes": int(minutes), "schedule": schedule, "channels": CHANNELS.get(deliver, ["discord"]),
        })
        await interaction.edit_original_response(content=created_text(rider.language, reminder), view=None)

    @add.autocomplete("stop")
    async def stop_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await suggest_stops(interaction, current)

    @add.autocomplete("start")
    @add.autocomplete("end")
    async def time_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        """What was typed, then half hours; ``0730`` spares a phone's symbol keyboard."""
        typed = normalize_time(current)
        times = [f"{hour:02d}:{minute:02d}" for hour in range(5, 24) for minute in (0, 30)]
        digits = current.strip().replace("：", ":").lstrip("0")
        matching = [time for time in times if time.lstrip("0").startswith(digits)] if digits else times[2:]
        return as_choices((time, time) for time in ([typed] if typed else []) + matching)

    @app_commands.command(name="list", description="List your arrival reminders")
    async def list_(self, interaction: discord.Interaction) -> None:
        await open_below(interaction, open_reminders(Rider.of(interaction)))

    @app_commands.command(name="delete", description="Delete an arrival reminder")
    @app_commands.describe(reminder="Reminder")
    async def delete(self, interaction: discord.Interaction, reminder: str) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.bot.api.delete_reminder(rider.id, reminder)
        await interaction.followup.send(t(rider.language, "remind.deleted"), ephemeral=True)

    @app_commands.command(name="toggle", description="Pause or resume an arrival reminder")
    @app_commands.describe(reminder="Reminder")
    async def toggle(self, interaction: discord.Interaction, reminder: str) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        reminders = await self.bot.api.list_reminders(rider.id)
        current = next((item for item in reminders if item.get("reminder_id") == reminder), None)
        if current is None:
            raise UserError("remind.not_found")
        updated = await self.bot.api.update_reminder(rider.id, reminder, {"enabled": not current.get("enabled", True)})
        suffix = "" if updated.get("enabled", True) else " " + t(rider.language, "remind.paused")
        await interaction.followup.send(reminder_summary(rider.language, updated) + suffix, ephemeral=True)

    @delete.autocomplete("reminder")
    @toggle.autocomplete("reminder")
    async def reminder_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        rider = Rider.of(interaction)
        labels = [
            (reminder_summary(rider.language, reminder, plain=True), str(reminder.get("reminder_id")))
            for reminder in await in_time(self.bot.api.list_reminders(rider.id), [])
        ]
        return as_choices((label, value) for label, value in labels if current.strip().lower() in label.lower())


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(RemindersCog(bot))
