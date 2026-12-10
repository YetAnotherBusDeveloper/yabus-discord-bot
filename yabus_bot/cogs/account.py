"""/yabus link | unlink | status | about.

Linking never trusts the Discord user ID on its own: the bot only asks BusAPI
for a one-time code, and the user approves it on the YABus website while
signed in to an account that already owns this Discord identity.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..busapi import BusAPIError
from ..formatting import EMBED_COLOR, discord_time
from ..i18n import t
from ..ui import language_of, link_button, reply_error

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
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            status = await self.bot.api.status(interaction.user.id)
        except BusAPIError as exc:
            if not (exc.is_not_linked or exc.code == "auth_required"):
                await reply_error(interaction, exc)
                return
        else:
            await interaction.followup.send(
                t(language, "link.already", name=status.get("display_name") or "YABus"), ephemeral=True
            )
            return
        try:
            request = await self.bot.api.create_link_request(interaction.user.id, interaction.user.name)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        embed = discord.Embed(
            title=t(language, "link.title"),
            description=t(language, "link.body", expires=discord_time(request.get("expires_at"))),
            color=EMBED_COLOR,
        )
        view = discord.ui.View()
        button = link_button(t(language, "link.button"), request.get("url"), emoji="🔗")
        if button is not None:
            view.add_item(button)
        # Ephemeral: the code is personal and single-use.
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    @app_commands.command(name="unlink", description="Unlink your YABus account")
    async def unlink(self, interaction: discord.Interaction) -> None:
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            revoked = await self.bot.api.unlink(interaction.user.id)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        await interaction.followup.send(t(language, "unlink.done" if revoked else "unlink.none"), ephemeral=True)

    @app_commands.command(name="status", description="Show the linked YABus account")
    async def status(self, interaction: discord.Interaction) -> None:
        language = language_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            status = await self.bot.api.status(interaction.user.id)
        except BusAPIError as exc:
            await reply_error(interaction, exc)
            return
        scopes = "、".join(SCOPE_LABELS.get(scope, {}).get(language, scope) for scope in status.get("scopes") or [])
        await interaction.followup.send(
            t(language, "status.linked", name=status.get("display_name") or "YABus", scopes=scopes or "-"),
            ephemeral=True,
        )

    @app_commands.command(name="about", description="About the YABus bot")
    async def about(self, interaction: discord.Interaction) -> None:
        language = language_of(interaction)
        base = self.bot.config.app_link_base
        if language == "en":
            text = (
                "**YABus** — realtime buses for Taiwan.\n"
                "This bot only reads public transit data and, after you link your account, the favorites, "
                "reminders and trip requests you allowed. It never sees your location and stores nothing about you; "
                "revoke access any time on the YABus account page or with `/yabus unlink`."
            )
        else:
            text = (
                "**YABus**：台灣公車即時資訊。\n"
                "這個 Bot 只讀取公開的交通資料；連結帳號後，才會讀取你允許的收藏、提醒與乘車追蹤要求。"
                "Bot 不會取得你的位置，也不保存你的任何資料；隨時可以在 YABus 帳戶頁或用 `/yabus unlink` 取消連結。"
            )
        view = discord.ui.View()
        for label, url in (("YABus WebApp", base), ("GitHub", "https://github.com/YetAnotherBusDeveloper/yabus-discord-bot")):
            button = link_button(label, url, emoji=None)
            if button is not None:
                view.add_item(button)
        await interaction.response.send_message(text, view=view, ephemeral=True)


async def setup(bot: YABusBot) -> None:
    await bot.add_cog(AccountCog(bot))
