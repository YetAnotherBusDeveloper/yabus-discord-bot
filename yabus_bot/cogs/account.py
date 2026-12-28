"""/yabus link | unlink | status | help | about.

Linking never trusts the Discord user ID on its own: the bot only asks BusAPI
for a one-time code, and the user approves it on the YABus website while
signed in to an account that already owns this Discord identity.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..busapi import BusAPIError
from ..formatting import EMBED_COLOR, truncate
from ..i18n import command_description, mention, t
from ..ui import Rider, is_not_linked, link_button, send_link_request

if TYPE_CHECKING:
    from ..bot import YABusBot

SCOPE_LABELS = {
    "favorites:read": {"zh-TW": "讀取收藏", "en": "read favorites"},
    "devices:read": {"zh-TW": "列出裝置", "en": "list devices"},
    "trips:write": {"zh-TW": "遠端乘車追蹤", "en": "remote trip tracking"},
    "reminders:write": {"zh-TW": "到站提醒", "en": "arrival reminders"},
}


class AccountCog(commands.GroupCog, group_name="yabus", group_description="Your YABus account"):
    def __init__(self, bot: YABusBot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(name="link", description="Link your YABus account")
    async def link(self, interaction: discord.Interaction) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            status = await self.bot.api.status(rider.id)
        except BusAPIError as exc:
            if not is_not_linked(exc):
                raise
            await send_link_request(interaction, rider.language)
            return
        await interaction.followup.send(
            t(rider.language, "link.already", name=status.get("display_name") or "YABus"), ephemeral=True
        )

    @app_commands.command(name="unlink", description="Unlink your YABus account")
    async def unlink(self, interaction: discord.Interaction) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        revoked = await self.bot.api.unlink(rider.id)
        rider.transit.forget_account()
        await interaction.followup.send(t(rider.language, "unlink.done" if revoked else "unlink.none"), ephemeral=True)

    @app_commands.command(name="status", description="Show the linked YABus account")
    async def status(self, interaction: discord.Interaction) -> None:
        rider = Rider.of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        status = await self.bot.api.status(rider.id)
        scopes = "、".join(SCOPE_LABELS.get(scope, {}).get(rider.language, scope) for scope in status.get("scopes") or [])
        await interaction.followup.send(
            t(rider.language, "status.linked", name=status.get("display_name") or "YABus", scopes=scopes or "-"),
            ephemeral=True,
        )

    @app_commands.command(name="help", description="What this bot can do")
    async def help(self, interaction: discord.Interaction) -> None:
        language = Rider.of(interaction).language
        embed = discord.Embed(title=t(language, "help.title"), color=EMBED_COLOR,
                              description=truncate(t(language, "help.tips"), 4000))
        for command in self.bot.tree.get_commands():
            if isinstance(command, app_commands.ContextMenu):
                continue
            lines = "\n".join(
                f"{mention(language, leaf.qualified_name)}　{command_description(language, leaf.description)}"
                for leaf in _leaves(command)
            )
            embed.add_field(name=command_description(language, command.description), value=truncate(lines, 1024), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="about", description="About the YABus bot")
    async def about(self, interaction: discord.Interaction) -> None:
        language = Rider.of(interaction).language
        view = discord.ui.View()
        for label, url in (("YABus WebApp", self.bot.config.app_link_base),
                           ("GitHub", "https://github.com/YetAnotherBusDeveloper/yabus-discord-bot")):
            button = link_button(label, url, emoji=None)
            if button is not None:
                view.add_item(button)
        await interaction.response.send_message(t(language, "about.body"), view=view, ephemeral=True)


def _leaves(command: app_commands.Command | app_commands.Group) -> Iterator[app_commands.Command]:
    if isinstance(command, app_commands.Command):
        yield command
        return
    for child in command.commands:
        yield from _leaves(child)


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(AccountCog(bot))
