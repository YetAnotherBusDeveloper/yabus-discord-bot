"""/track — ask your phone to start YABus trip tracking.

The rider confirms in YABus on foreground entry or taps a notification to
open the route and start tracking. (Android 14+ does not let an app start a
location foreground service from the background, even for a high-priority
push, but a notification tap is allowed.) Progress comes back through the
BusAPI event outbox and updates this command's ephemeral response.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from .. import applinks
from ..busapi import BusAPIError
from ..embeds import trip_embed
from ..formatting import discord_time, truncate
from ..i18n import t
from ..ui import OwnerView, error_text, language_of, link_button, reply_error
from .transit import parse_path_stop, route_autocomplete_choices, stop_choices

if TYPE_CHECKING:
    from ..bot import YABusBot

OPEN_STATUSES = {"pending", "delivered", "opened"}
# Matches the interaction token lifetime (15 min) minus a margin.
INTERACTION_TIMEOUT = 14 * 60


def startable_devices(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    usable = [device for device in devices if device.get("can_start_trip")]
    return sorted(usable, key=lambda device: -(device.get("last_seen_at") or 0))


class TripControls(OwnerView):
    def __init__(self, bot: YABusBot, owner_id: int, language: str, request: dict[str, Any]) -> None:
        super().__init__(owner_id, timeout=INTERACTION_TIMEOUT)
        self.bot = bot
        self.language = language
        self.request = request
        if request.get("status") in OPEN_STATUSES:
            cancel = discord.ui.Button(label=t(language, "common.cancel"), style=discord.ButtonStyle.danger, emoji="✖️")
            cancel.callback = self._on_cancel  # type: ignore[method-assign]
            self.add_item(cancel)
        link = link_button(t(language, "common.open_app"), applinks.absolute(bot.config.app_link_base, request.get("app_link")))
        if link is not None:
            self.add_item(link)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        try:
            updated = await self.bot.api.cancel_trip_request(interaction.user.id, str(self.request["request_id"]))
        except BusAPIError as exc:
            if exc.status == 409:
                # Already finished on the phone; show the real outcome.
                updated = await self.bot.api.get_trip_request(interaction.user.id, str(self.request["request_id"]))
            else:
                raise
        self.bot.trip_registry.forget(str(self.request["request_id"]))
        view = TripControls(self.bot, self.owner_id, self.language, updated)
        await interaction.response.edit_message(embed=trip_embed(self.language, updated), view=view)
        self.stop()



class DevicePicker(OwnerView):
    def __init__(self, cog: TripsCog, owner_id: int, language: str, devices: list[dict[str, Any]],
                 trip: dict[str, Any], origin: discord.Interaction) -> None:
        super().__init__(owner_id, timeout=300)
        self.cog = cog
        self.trip = trip
        self.language = language
        self.origin = origin
        options = [
            discord.SelectOption(
                label=truncate(str(device.get("device_name") or device.get("device_id")), 100),
                value=str(device.get("device_id")),
                description=truncate(str(device.get("push_platform") or t(language, "track.in_app")), 100),
            )
            for device in devices[:25]
        ]
        select = discord.ui.Select(placeholder="📱", options=options)
        select.callback = self._on_select  # type: ignore[method-assign]
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        device_id = interaction.data.get("values", [""])[0] if interaction.data else ""  # type: ignore[union-attr]
        await interaction.response.defer()
        await self.cog.send_request(self.origin, self.language, device_id=device_id, **self.trip)
        self.stop()


class TripsCog(commands.Cog):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot

    @app_commands.command(name="track", description="Start trip tracking on your phone")
    @app_commands.describe(route="Route name or number", board="Boarding stop", dest="Destination stop",
                           device="Phone to start tracking on")
    async def track(self, interaction: discord.Interaction, route: str, board: str, dest: str,
                    device: str | None = None) -> None:
        language = language_of(interaction)
        boarding, destination = parse_path_stop(board), parse_path_stop(dest)
        if boarding is None or destination is None:
            await interaction.response.send_message(t(language, "error.stop_not_found"), ephemeral=True)
            return
        if boarding[0] != destination[0] or boarding[1] == destination[1]:
            await interaction.response.send_message(t(language, "track.bad_order"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        trip = {"routeid": route.strip(), "pathid": boarding[0], "board_stopid": boarding[1], "dest_stopid": destination[1]}
        if device is None:
            try:
                devices = startable_devices(await self.bot.api.device_targets(interaction.user.id))
            except BusAPIError as exc:
                await reply_error(interaction, exc)
                return
            if not devices:
                await interaction.edit_original_response(content=t(language, "track.no_devices"))
                return
            if len(devices) > 1:
                picker = DevicePicker(self, interaction.user.id, language, devices, trip, interaction)
                lines = [
                    t(language, "track.device_hint", name=d.get("device_name") or d.get("device_id"),
                      seen=discord_time(d.get("last_seen_at")))
                    for d in devices[:10]
                ]
                await interaction.edit_original_response(content="\n".join(lines), view=picker)
                return
            await self.send_request(
                interaction, language, device_id=str(devices[0]["device_id"]), freshly_selected=True, **trip
            )
            return
        await self.send_request(interaction, language, device_id=device, **trip)

    async def send_request(self, interaction: discord.Interaction, language: str, *, device_id: str, routeid: str,
                           pathid: int, board_stopid: str, dest_stopid: str, freshly_selected: bool = False) -> None:
        try:
            # Autocomplete and the five-minute picker can both go stale.
            # A withdrawn target must not silently fall back to another phone.
            if not freshly_selected:
                current = startable_devices(await self.bot.api.device_targets(interaction.user.id))
                if not any(str(target["device_id"]) == device_id for target in current):
                    await interaction.edit_original_response(
                        content=t(language, "track.device_unavailable"), view=None, embed=None
                    )
                    return
            request = await self.bot.api.create_trip_request(
                interaction.user.id, device_id=device_id, routeid=routeid, pathid=pathid,
                board_stopid=board_stopid, dest_stopid=dest_stopid,
            )
        except BusAPIError as exc:
            await interaction.edit_original_response(content=error_text(language, exc), view=None, embed=None)
            return
        content = t(language, "track.duplicate") if request.get("duplicate") else None
        view = TripControls(self.bot, interaction.user.id, language, request)
        message = await interaction.edit_original_response(content=content, embed=trip_embed(language, request), view=view)
        view.message = message
        if request.get("status") in OPEN_STATUSES:
            # Status events from BusAPI edit this response while the token lives.
            self.bot.trip_registry.remember(str(request["request_id"]), interaction, language)

    @track.autocomplete("route")
    async def route_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await route_autocomplete_choices(self.bot, current)

    @track.autocomplete("board")
    async def board_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await stop_choices(self.bot, getattr(interaction.namespace, "route", None), current)

    @track.autocomplete("dest")
    async def dest_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        after = parse_path_stop(getattr(interaction.namespace, "board", None))
        return await stop_choices(self.bot, getattr(interaction.namespace, "route", None), current, after=after)

    @track.autocomplete("device")
    async def device_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        try:
            devices = startable_devices(await self.bot.api.device_targets(interaction.user.id))
        except BusAPIError:
            return []
        needle = current.strip().lower()
        return [
            app_commands.Choice(name=truncate(str(d.get("device_name") or d.get("device_id")), 100), value=str(d["device_id"]))
            for d in devices
            if not needle or needle in str(d.get("device_name") or "").lower()
        ][:25]


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(TripsCog(bot))
