"""Arrival reminders: the form that sets one up, and the list to manage them."""

from __future__ import annotations

import re
from typing import Any

import discord

from ..embeds import reminders_embed
from ..formatting import describe_channels, describe_schedule, reminder_summary, truncate
from ..i18n import t
from ..ui import OwnerModal, OwnerView, Rider, UserError

_TIME = re.compile(r"([01]?\d|2[0-3])[:：.]?([0-5]\d)")
_RANGE = re.compile(r"\s*(?:[-–—~～至到]|to)\s*|\s+")
WEEKDAY_SETS = {"daily": [1, 2, 3, 4, 5, 6, 7], "weekdays": [1, 2, 3, 4, 5], "weekends": [6, 7]}
CHANNELS = {"discord": ["discord"], "app": ["app"], "both": ["discord", "app"]}
# How long a one-time reminder waits, as offered in the form.
ONCE_MINUTES = (30, 60, 180)
UNCHANGED = "unchanged"


def normalize_time(value: str | None) -> str | None:
    """``7:30``, ``07：30`` or ``0730`` as ``07:30``."""
    match = _TIME.fullmatch((value or "").strip())
    return f"{int(match.group(1)):02d}:{match.group(2)}" if match else None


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


def split_window(text: str) -> tuple[str | None, str | None]:
    """``"07:30-09:00"`` as its two ends."""
    parts = [part for part in _RANGE.split(text.strip()) if part]
    return (parts[0], parts[1]) if len(parts) == 2 else (None, None)


def created_text(language: str, reminder: dict[str, Any]) -> str:
    lines = [t(language, "remind.created", summary=reminder_summary(language, reminder))]
    for warning in reminder.get("warnings") or []:
        key = f"remind.warn.{warning}"
        text = t(language, key)
        if text != key:
            lines.append(text)
    if "discord" in (reminder.get("channels") or []):
        lines.append(t(language, "remind.warn.dm"))
    return "\n".join(lines)


class ReminderForm(OwnerModal):
    """Sets up a reminder for ``stop``, or changes an existing one."""

    def __init__(self, rider: Rider, *, name: str, stop: dict[str, Any] | None = None,
                 manager: ReminderManager | None = None, reminder: dict[str, Any] | None = None) -> None:
        super().__init__(f"🔔 {name}")
        self.rider = rider
        self.target = stop or {}
        self.manager = manager
        self.reminder = reminder or {}
        language, schedule = rider.language, self.reminder.get("schedule") or {}
        weekly = schedule if schedule.get("type") == "weekly" else {}
        same_days = next((key for key, days in WEEKDAY_SETS.items() if days == sorted(weekly.get("weekdays") or [])), None)

        self.minutes: discord.ui.TextInput[Any] = discord.ui.TextInput(
            default=str(self.reminder.get("threshold_minutes") or 5), max_length=2,
        )
        options = [
            discord.SelectOption(label=t(language, "remind.once_within", minutes=minutes), value=f"once:{minutes}",
                                 default=not self.reminder and minutes == 60)
            for minutes in ONCE_MINUTES
        ] + [
            discord.SelectOption(label=t(language, f"remind.days.{key}"), value=key, default=key == same_days)
            for key in WEEKDAY_SETS
        ]
        if self.reminder and same_days is None:  # A one-time reminder under way, or days only the app offers.
            options.insert(0, discord.SelectOption(
                label=truncate(t(language, "remind.keep", schedule=describe_schedule(language, schedule, plain=True)), 100),
                value=UNCHANGED, default=True,
            ))
        self.when: discord.ui.Select[Any] = discord.ui.Select(options=options)
        self.window: discord.ui.TextInput[Any] = discord.ui.TextInput(
            required=False, max_length=20, placeholder="07:30-09:00",
            default=f"{weekly['start']}-{weekly['end']}" if weekly.get("start") and weekly.get("end") else None,
        )
        channels = sorted(self.reminder.get("channels") or ["discord"])
        self.deliver: discord.ui.Select[Any] = discord.ui.Select(options=[
            discord.SelectOption(label=describe_channels(language, chosen), value=key, default=sorted(chosen) == channels)
            for key, chosen in CHANNELS.items()
        ])
        for key, item, hint in (
            ("remind.form.minutes", self.minutes, None),
            ("remind.form.when", self.when, None),
            ("remind.form.window", self.window, "remind.form.window_hint"),
            ("remind.form.deliver", self.deliver, None),
        ):
            self.add_item(discord.ui.Label(text=t(language, key), component=item, description=t(language, hint) if hint else None))

    def body(self) -> dict[str, Any]:
        """What the form says, as BusAPI takes it."""
        minutes = self.minutes.value.strip()
        if not minutes.isdecimal() or not 1 <= int(minutes) <= 30:
            raise UserError("remind.bad_minutes")
        body = {"threshold_minutes": int(minutes), "channels": CHANNELS[self.deliver.values[0]]}
        when, _, within = self.when.values[0].partition(":")
        if when != UNCHANGED:
            start, end = split_window(self.window.value)
            try:
                body["schedule"] = build_schedule(when, start=start, end=end, within=int(within or 0))
            except ValueError as exc:
                raise UserError(str(exc)) from exc
        return body

    async def on_submit(self, interaction: discord.Interaction) -> None:
        body = self.body()
        if self.manager is not None:
            # Not the one chosen by now: that may be another, picked while the form was open.
            await self.manager.change(interaction, str(self.reminder["reminder_id"]), body)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        reminder = await self.rider.bot.api.create_reminder(self.rider.id, {**self.target, **body})
        await interaction.followup.send(created_text(self.rider.language, reminder), ephemeral=True)


class ReminderManager(OwnerView):
    """The rider's reminders; pick one to pause, change or delete it."""

    def __init__(self, rider: Rider, reminders: list[dict[str, Any]]) -> None:
        super().__init__(rider.id)
        self.rider = rider
        self.language = rider.language
        self.reminders = reminders
        self.chosen: str | None = None

    def _current(self) -> dict[str, Any] | None:
        return next((item for item in self.reminders if str(item.get("reminder_id")) == self.chosen), None)

    def render(self) -> dict[str, Any]:
        language, current = self.language, self._current()
        self.clear_items()
        self.add_select("reminder", self._on_choose, t(language, "remind.choose"), [
            discord.SelectOption(
                label=truncate(f"{index}. {item.get('route_name') or item.get('routeid')}・"
                               f"{item.get('stop_name') or item.get('stopid')}", 100),
                description=truncate(describe_schedule(language, item.get("schedule") or {}, plain=True), 100),
                value=str(item.get("reminder_id")), default=item is current,
                emoji=None if item.get("enabled", True) else "⏸️",
            )
            for index, item in enumerate(self.reminders, start=1)
        ], row=0)
        if self.reminders:
            idle, paused = current is None, current is not None and not current.get("enabled", True)
            self.add_button("toggle", self._on_toggle, t(language, "remind.resume" if paused else "remind.pause"),
                            emoji="▶️" if paused else "⏸️", row=1, disabled=idle)
            self.add_button("edit", self._on_edit, t(language, "remind.edit"), emoji="✏️", row=1, disabled=idle)
            self.add_button("delete", self._on_delete, t(language, "remind.delete"), emoji="🗑️", row=1, disabled=idle,
                            style=discord.ButtonStyle.danger)
        return {"content": None, "embed": reminders_embed(language, self.reminders, chosen=self.chosen), "view": self}

    async def _reload(self) -> None:
        self.reminders = await self.rider.bot.api.list_reminders(self.owner_id)

    async def _on_choose(self, interaction: discord.Interaction, value: str) -> None:
        self.chosen = value
        await self.show(interaction)

    async def change(self, interaction: discord.Interaction, reminder_id: str, body: dict[str, Any]) -> None:
        await interaction.response.defer()
        await self.rider.bot.api.update_reminder(self.owner_id, reminder_id, body)
        await self._reload()
        await self.show(interaction)

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        current = self._current()
        if current is None:  # Pressed on a copy of the list that has not caught up.
            await self.show(interaction)
            return
        await self.change(interaction, str(current["reminder_id"]), {"enabled": not current.get("enabled", True)})

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        current = self._current()
        if current is None:
            await self.show(interaction)
            return
        await interaction.response.send_modal(ReminderForm(
            self.rider, name=f"{current.get('route_name') or ''} {current.get('stop_name') or ''}", manager=self, reminder=current,
        ))

    async def _on_delete(self, interaction: discord.Interaction) -> None:
        current = self._current()
        if current is None:
            await self.show(interaction)
            return
        deleted = str(current["reminder_id"])
        await interaction.response.defer()
        await self.rider.bot.api.delete_reminder(self.owner_id, deleted)
        if self.chosen == deleted:
            self.chosen = None
        await self._reload()
        await self.show(interaction)


async def open_reminders(rider: Rider) -> ReminderManager:
    return ReminderManager(rider, await rider.bot.api.list_reminders(rider.id))
