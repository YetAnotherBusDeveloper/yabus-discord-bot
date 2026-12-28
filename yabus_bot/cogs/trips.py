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
from ..formatting import build_route_view, discord_time, truncate
from ..i18n import t
from ..lookup import as_choices, in_time, pick_route, pick_stop, suggest_routes, suggest_stops
from ..search import is_route_id, parse_path_stop
from ..ui import OwnerView, Rider, UserError, error_text, language_of, reply_error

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
            self.add_button("cancel", self._on_cancel, t(language, "common.cancel"), emoji="✖️", style=discord.ButtonStyle.danger)
        self.add_link(t(language, "common.open_app"), applinks.absolute(bot.config.app_link_base, request.get("app_link")))

    async def on_timeout(self) -> None:
        # Once the phone has answered, its outcome is on this message instead.
        if str(self.request["request_id"]) in self.bot.trip_registry:
            await super().on_timeout()

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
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
        await interaction.edit_original_response(embed=trip_embed(self.language, updated), view=view)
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
    @app_commands.describe(route="Route number or name; add a city to narrow it down: 台中 300", board="Boarding stop",
                           dest="Destination stop", device="Phone to start tracking on")
    @app_commands.autocomplete(route=suggest_routes)
    async def track(self, interaction: discord.Interaction, route: str, board: str, dest: str,
                    device: str | None = None) -> None:
        rider = Rider(self.bot, interaction.user.id, language_of(interaction))
        await interaction.response.defer(ephemeral=True, thinking=True)
        trip = await self.settle(rider, interaction, route.strip(), board, dest)
        if trip is not None:
            await self.start(interaction, rider.language, trip, device)

    async def settle(self, rider: Rider, interaction: discord.Interaction, route: str, board: str,
                     dest: str) -> dict[str, Any] | None:
        """The trip meant by suggestions or typed text, asking about what is not clear."""
        boarding, destination = parse_path_stop(board), parse_path_stop(dest)
        if not is_route_id(route) or boarding is None or destination is None:
            routeid = await pick_route(rider, interaction, route)
            if routeid is None:
                return None
            route, view = routeid, build_route_view(await rider.transit.route_static(routeid), None)
            boarding = await pick_stop(rider, interaction, view, board, pathid=destination[0] if destination else None)
            if boarding is None:
                return None
            destination = await pick_stop(rider, interaction, view, dest, pathid=boarding[0])
            if destination is None:
                return None
        if boarding[0] != destination[0] or boarding[1] == destination[1]:
            raise UserError("track.bad_order")
        return {"routeid": route, "pathid": boarding[0], "board_stopid": boarding[1], "dest_stopid": destination[1]}

    async def start(self, interaction: discord.Interaction, language: str, trip: dict[str, Any],
                    device: str | None = None) -> None:
        """Send a trip to a phone, asking which one if there are several. ``interaction`` is deferred."""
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
        await interaction.edit_original_response(content=content, embed=trip_embed(language, request), view=view)
        view.drawn_by(interaction)
        if request.get("status") in OPEN_STATUSES:
            # Status events from BusAPI edit this response while the token lives.
            self.bot.trip_registry.remember(str(request["request_id"]), interaction, language)

    @track.autocomplete("board")
    async def board_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await suggest_stops(interaction, current)

    @track.autocomplete("dest")
    async def dest_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await suggest_stops(interaction, current, after=parse_path_stop(getattr(interaction.namespace, "board", None)))

    @track.autocomplete("device")
    async def device_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        devices = await in_time(self.bot.api.device_targets(interaction.user.id), [])
        return as_choices(
            (str(d.get("device_name") or d.get("device_id")), str(d["device_id"]))
            for d in startable_devices(devices)
            if current.strip().lower() in str(d.get("device_name") or "").lower()
        )


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(TripsCog(bot))
