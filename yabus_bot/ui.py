"""Shared Discord UI helpers: error replies, owner-only views, link buttons."""

from __future__ import annotations

import logging
from typing import Any

import discord

from .busapi import BusAPIError
from .i18n import lang, t

log = logging.getLogger(__name__)


def language_of(interaction: discord.Interaction) -> str:
    return lang(interaction.locale)


def error_text(language: str, exc: BaseException) -> str:
    if isinstance(exc, BusAPIError):
        if exc.code == "service_not_configured":
            return t(language, "error.account_disabled")
        if exc.is_primary_unavailable:
            return t(language, "error.primary_unavailable")
        if exc.is_not_linked or exc.code == "auth_required":
            return t(language, "error.not_linked")
        if exc.is_rate_limited:
            return t(language, "error.rate_limited")
        if exc.is_unreachable or exc.status >= 500:
            return t(language, "error.unreachable")
        if exc.code in {"route_not_found", "invalid_route"} or (exc.status == 404 and "Route" in exc.message):
            return t(language, "error.route_not_found")
        if exc.code in {"stop_not_found", "path_not_found"}:
            return t(language, "error.stop_not_found")
        if exc.code == "invalid_trip":
            return t(language, "track.bad_order")
        if exc.status in {400, 404, 409, 422}:
            # BusAPI's own validation messages are precise; show them.
            return f"⚠️ {exc.message}"
    log.exception("unexpected error", exc_info=exc)
    return t(language, "error.generic")


async def reply(
    interaction: discord.Interaction,
    content: str | None = None,
    *,
    embed: discord.Embed | None = None,
    view: discord.ui.View | None = None,
    ephemeral: bool = True,
) -> None:
    """Respond or follow up, whichever is still possible."""
    kwargs: dict[str, Any] = {"content": content, "ephemeral": ephemeral}
    if embed is not None:
        kwargs["embed"] = embed
    if view is not None:
        kwargs["view"] = view
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


async def reply_error(interaction: discord.Interaction, exc: BaseException) -> None:
    try:
        await reply(interaction, error_text(language_of(interaction), exc), ephemeral=True)
    except discord.HTTPException:
        log.warning("could not deliver an error reply", exc_info=True)


def link_button(label: str, url: str | None, *, emoji: str | None = "📱") -> discord.ui.Button[Any] | None:
    if not url:
        return None
    return discord.ui.Button(style=discord.ButtonStyle.link, label=label[:80], url=url, emoji=emoji)


class OwnerView(discord.ui.View):
    """A view only the user who ran the command can operate."""

    def __init__(self, owner_id: int, *, timeout: float = 600) -> None:
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.message: discord.InteractionMessage | discord.WebhookMessage | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(t(language_of(interaction), "error.not_your_view"), ephemeral=True)
        return False

    async def on_timeout(self) -> None:
        # Keep link buttons, disable the rest.
        for item in self.children:
            if not (isinstance(item, discord.ui.Button) and item.style is discord.ButtonStyle.link):
                item.disabled = True  # type: ignore[attr-defined]
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item[Any]) -> None:
        await reply_error(interaction, error)
