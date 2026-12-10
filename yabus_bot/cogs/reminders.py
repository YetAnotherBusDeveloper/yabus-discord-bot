"""/remind add | list | delete | toggle — arrival reminders stored in BusAPI.

BusAPI evaluates reminders on its primary and pushes them to the app and/or
to the bot's event outbox (delivered as a DM by :mod:`yabus_bot.events`), so
nothing here runs on a timer and a bot restart loses nothing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from ..busapi import BusAPIError
from ..embeds import reminders_embed
from ..formatting import reminder_summary, truncate
from ..i18n import t
from ..ui import language_of, reply_error
from .transit import parse_path_stop, route_autocomplete_choices, stop_choices

if TYPE_CHECKING:
    from ..bot import YABusBot

_TIME = re.compile(r"^([01]?\d|2[0-3])[:：]([0-5]\d)$")
WEEKDAY_SETS = {"daily": [1, 2, 3, 4, 5, 6, 7], "weekdays": [1, 2, 3, 4, 5], "weekends": [6, 7]}
CHANNELS = {"discord": ["discord"], "app": ["app"], "both": ["discord", "app"]}


def normalize_time(value: str | None) -> str | None:
    if value is None:
        return None
    match = _TIME.match(value.strip())
    if not match:
        return None
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def build_schedule(when: str, *, start: str | None, end: str | None, within: int) -> dict[str, Any]:
    """Raises ValueError("remind.need_window" | "remind.bad_time") for the i18n key."""
    if when == "once":
        return {"once_minutes": within}
    if start is None or end is None:
        raise ValueError("remind.need_window")
    start_text, end_text = normalize_time(start), normalize_time(end)
    if start_text is None or end_text is None:
        raise ValueError("remind.bad_time")
    return {"weekdays": WEEKDAY_SETS[when], "start": start_text, "end": end_text}


class RemindersCog(commands.GroupCog, group_name="remind", group_description="Arrival reminders"):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(name="add", description="Remind me before a bus reaches a stop")
    @app_commands.describe(
        route="Route name or number",
        stop="Stop name",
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
        language = language_of(interaction)
        picked = parse_path_stop(stop)
        if picked is None:
            await interaction.response.send_message(t(language, "error.stop_not_found"), ephemeral=True)
            return
        try:
            schedule = build_schedule(when, start=start, end=end, within=within)
        except ValueError as exc:
            await interaction.response.send_message(t(language, str(exc)), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        pathid, stopid = picked
        body = {
            "routeid": route.strip(),
            "pathid": pathid,
            "stopid": stopid,
            "threshold_minutes": int(minutes),
            "schedule": schedule,
            "channels": CHANNELS.get(deliver, ["discord"]),
        }
        try:
            reminder = await self.bot.api.create_reminder(interaction.user.id, body)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        lines = [t(language, "remind.created", summary=reminder_summary(language, reminder))]
        for warning in reminder.get("warnings") or []:
            key = f"remind.warn.{warning}"
            text = t(language, key)
            if text != key:
                lines.append(text)
        if "discord" in body["channels"]:
            lines.append(t(language, "remind.warn.dm"))
        await interaction.followup.send("\n".join(lines), ephemeral=True)

    @add.autocomplete("route")
    async def route_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await route_autocomplete_choices(self.bot, current)

    @add.autocomplete("stop")
    async def stop_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await stop_choices(self.bot, getattr(interaction.namespace, "route", None), current)

    @app_commands.command(name="list", description="List your arrival reminders")
    async def list_(self, interaction: discord.Interaction) -> None:
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            reminders = await self.bot.api.list_reminders(interaction.user.id)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        await interaction.followup.send(embed=reminders_embed(language, reminders), ephemeral=True)

    @app_commands.command(name="delete", description="Delete an arrival reminder")
    @app_commands.describe(reminder="Reminder")
    async def delete(self, interaction: discord.Interaction, reminder: str) -> None:
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.bot.api.delete_reminder(interaction.user.id, reminder)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        await interaction.followup.send(t(language, "remind.deleted"), ephemeral=True)

    @app_commands.command(name="toggle", description="Pause or resume an arrival reminder")
    @app_commands.describe(reminder="Reminder")
    async def toggle(self, interaction: discord.Interaction, reminder: str) -> None:
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            reminders = await self.bot.api.list_reminders(interaction.user.id)
            current = next((item for item in reminders if item.get("reminder_id") == reminder), None)
            if current is None:
                raise BusAPIError(404, "reminder_not_found", "Reminder not found.")
            updated = await self.bot.api.update_reminder(
                interaction.user.id, reminder, {"enabled": not current.get("enabled", True)}
            )
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        suffix = "" if updated.get("enabled", True) else " " + t(language, "remind.paused")
        await interaction.followup.send(reminder_summary(language, updated) + suffix, ephemeral=True)

    @delete.autocomplete("reminder")
    @toggle.autocomplete("reminder")
    async def reminder_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        language = language_of(interaction)
        try:
            reminders = await self.bot.api.list_reminders(interaction.user.id)
        except BusAPIError:
            return []
        needle = current.strip().lower()
        choices = []
        for reminder in reminders:
            label = truncate(reminder_summary(language, reminder).replace("**", ""), 100)
            if needle and needle not in label.lower():
                continue
            choices.append(app_commands.Choice(name=label, value=str(reminder.get("reminder_id"))))
        return choices[:25]


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(RemindersCog(bot))
