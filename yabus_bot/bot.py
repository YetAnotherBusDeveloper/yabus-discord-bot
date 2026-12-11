"""The bot: wiring of config, BusAPI client, cogs and the event poller."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .busapi import BusAPIClient
from .config import BotConfig
from .events import DiscordSink, EventDispatcher, EventPoller, TripInteractionRegistry, UserLanguages
from .i18n import CommandTranslator, lang
from .services import TransitData

log = logging.getLogger(__name__)

EXTENSIONS = (
    "yabus_bot.cogs.transit",
    "yabus_bot.cogs.account",
    "yabus_bot.cogs.reminders",
    "yabus_bot.cogs.trips",
)


class YABusBot(commands.Bot):
    def __init__(self, config: BotConfig, *, api: BusAPIClient | None = None) -> None:
        # Slash commands only: no privileged intents, no message content.
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            help_command=None,
            intents=intents,
            # Usable both as a server app and as a user-installed app, in
            # servers, DMs with the bot and group DMs.
            allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
            allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.config = config
        self.api = api or BusAPIClient(
            config.busapi_base_url, service_token=config.busapi_service_token, timeout=config.busapi_timeout
        )
        self.transit = TransitData(self.api)
        self.trip_registry = TripInteractionRegistry()
        self.user_languages = UserLanguages()
        self.poller = EventPoller(
            self.api,
            EventDispatcher(DiscordSink(self), self.trip_registry, self.user_languages, app_base=config.app_link_base),
        )

    async def setup_hook(self) -> None:
        await self.tree.set_translator(CommandTranslator())
        for extension in EXTENSIONS:
            await self.load_extension(extension)
        if self.config.dev_guild_id:
            guild = discord.Object(id=self.config.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("synced %d commands to dev guild %s", len(synced), self.config.dev_guild_id)
        elif self.config.sync_commands:
            synced = await self.tree.sync()
            log.info("synced %d global commands", len(synced))
        if self.config.event_poller_enabled and self.api.has_service_token:
            self.poller.start()
        elif self.config.event_poller_enabled:
            log.warning("BUSAPI_SERVICE_TOKEN is empty: account features and the event poller are disabled")

    async def on_ready(self) -> None:
        log.info("ready as %s (%s)", self.user, getattr(self.user, "id", "?"))

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        # Language for later DMs (reminders) -- kept in memory only.
        self.user_languages.record(interaction.user.id, lang(interaction.locale))

    async def close(self) -> None:
        await self.poller.stop()
        await self.api.aclose()
        await super().close()
