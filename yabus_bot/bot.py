"""The bot: wiring of config, BusAPI client, cogs and the event poller."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator

import discord
from discord import app_commands
from discord.ext import commands

from .busapi import BusAPIClient
from .config import BotConfig
from .events import DiscordSink, EventDispatcher, EventPoller, TripInteractionRegistry, UserLanguages
from .i18n import CommandTranslator, lang, register_commands
from .memory import RecentLookups
from .services import TransitData
from .ui import LiveView, reply_error
from .views.stops import StopNowButton

log = logging.getLogger(__name__)

EXTENSIONS = (
    "yabus_bot.cogs.transit",
    "yabus_bot.cogs.account",
    "yabus_bot.cogs.reminders",
    "yabus_bot.cogs.trips",
)


class CommandTree(app_commands.CommandTree):
    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError, /) -> None:
        # Without an answer the user would be left with "thinking..." for 15 minutes.
        await reply_error(interaction, getattr(error, "original", error))


class YABusBot(commands.Bot):
    def __init__(self, config: BotConfig, *, api: BusAPIClient | None = None) -> None:
        # Slash commands only: no privileged intents, no message content.
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            help_command=None,
            tree_cls=CommandTree,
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
        self.recent = RecentLookups()
        self.live_views: dict[int, LiveView] = {}  # by user ID
        self.trip_registry = TripInteractionRegistry()
        self.user_languages = UserLanguages()
        self.poller = EventPoller(
            self.api,
            EventDispatcher(DiscordSink(self), self.trip_registry, self.user_languages, app_base=config.app_link_base),
        )

    async def setup_hook(self) -> None:
        self.add_dynamic_items(StopNowButton)
        await self.tree.set_translator(CommandTranslator())
        for extension in EXTENSIONS:
            await self.load_extension(extension)
        await self._register_commands()
        if self.config.event_poller_enabled and self.api.has_service_token:
            self.poller.start()
        elif self.config.event_poller_enabled:
            log.warning("BUSAPI_SERVICE_TOKEN is empty: account features and the event poller are disabled")

    async def _register_commands(self) -> None:
        """Sync the commands if asked to, and learn their IDs so messages can link to them."""
        if self.config.dev_guild_id:
            guild = discord.Object(id=self.config.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            registered = await self.tree.sync(guild=guild)
            log.info("synced %d commands to dev guild %s", len(registered), self.config.dev_guild_id)
        elif self.config.sync_commands:
            registered = await self.tree.sync()
            log.info("synced %d global commands", len(registered))
        else:
            try:
                registered = await self.tree.fetch_commands()
            except discord.HTTPException as exc:
                log.warning("could not read the registered commands: %s", exc)
                return
            missing = {command.qualified_name for command in self.tree.walk_commands()} - set(_registered_names(registered))
            if missing:
                log.warning("Discord does not know these commands yet: %s. Start once with SYNC_COMMANDS=1.",
                            ", ".join(sorted(missing)))
        register_commands(registered)

    async def on_ready(self) -> None:
        log.info("ready as %s (%s)", self.user, getattr(self.user, "id", "?"))

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        # Language for later DMs (reminders) -- kept in memory only.
        self.user_languages.record(interaction.user.id, lang(interaction.locale))

    async def close(self) -> None:
        await self.poller.stop()
        await self.api.aclose()
        await super().close()


def _registered_names(registered: Iterable[app_commands.AppCommand | app_commands.AppCommandGroup]) -> Iterator[str]:
    """Qualified names, groups included."""
    for command in registered:
        yield getattr(command, "qualified_name", command.name)
        yield from _registered_names(option for option in command.options if isinstance(option, app_commands.AppCommandGroup))
