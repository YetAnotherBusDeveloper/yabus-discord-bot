"""Shared Discord UI: error replies, owner-only views, live updates, prompts."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import discord

from .busapi import BusAPIError
from .formatting import EMBED_COLOR, discord_time, page_count
from .i18n import lang, t

if TYPE_CHECKING:
    from .bot import YABusBot
    from .services import TransitData

log = logging.getLogger(__name__)

# Discord's limits.
MAX_OPTIONS = 25

NOT_LINKED_CODES = frozenset({"auth_required"})


class UserError(Exception):
    """Something the user should be told, as a string key: raise it and the error handlers reply."""

    def __init__(self, key: str, **values: Any) -> None:
        super().__init__(key)
        self.key = key
        self.values = values


def language_of(interaction: discord.Interaction) -> str:
    return lang(interaction.locale)


@dataclass(frozen=True)
class Rider:
    """Who a command or screen is for."""

    bot: YABusBot
    id: int
    language: str

    @classmethod
    def of(cls, interaction: discord.Interaction) -> Rider:
        return cls(interaction.client, interaction.user.id, language_of(interaction))  # type: ignore[arg-type]

    @property
    def transit(self) -> TransitData:
        return self.bot.transit.as_user(self.id)

    @property
    def regions(self) -> tuple[str, ...]:
        """Cities they have been looking at, most recent first."""
        return self.bot.recent.regions(self.id)


def error_text(language: str, exc: BaseException) -> str:
    if isinstance(exc, UserError):
        return t(language, exc.key, **exc.values)
    if isinstance(exc, BusAPIError):
        if exc.code == "service_not_configured":
            return t(language, "error.account_disabled")
        if exc.is_primary_unavailable:
            return t(language, "error.primary_unavailable")
        if is_not_linked(exc):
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
        if exc.code == "reminder_limit":
            return t(language, "remind.limit")
        if exc.status in {400, 404, 409, 422}:
            # BusAPI's own validation messages are precise; show them.
            return f"⚠️ {exc.message}"
    log.exception("unexpected error", exc_info=exc)
    return t(language, "error.generic")


def is_not_linked(exc: BaseException) -> bool:
    return isinstance(exc, BusAPIError) and (exc.is_not_linked or exc.code in NOT_LINKED_CODES)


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
    language = language_of(interaction)
    try:
        await reply(interaction, error_text(language, exc), ephemeral=True,
                    view=LinkPrompt(interaction.user.id, language) if is_not_linked(exc) else None)
    except discord.HTTPException:
        log.warning("could not deliver an error reply", exc_info=True)


def link_button(label: str, url: str | None, *, emoji: str | None = "📱",
                row: int | None = None) -> discord.ui.Button[Any] | None:
    if not url:
        return None
    return discord.ui.Button(style=discord.ButtonStyle.link, label=label[:80], url=url, emoji=emoji, row=row)


Callback = Callable[[discord.Interaction], Awaitable[None]]


class OwnerView(discord.ui.View):
    """A view only the user who ran the command can operate.

    It redraws its own message in place (:meth:`show`), always through the
    newest interaction, because an interaction's token expires after 15 minutes.
    """

    # The 15 minutes, less a margin.
    EDITABLE_FOR = 14 * 60.0

    def __init__(self, owner_id: int, *, timeout: float = 600) -> None:
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self._idle_timeout = timeout
        self._edit: Callable[..., Awaitable[Any]] | None = None
        self._editable_until = 0.0
        self._parts: dict[str, discord.ui.Item[Any]] = {}

    def render(self) -> dict[str, Any]:
        """The message: ``content`` / ``embed`` / ``view``."""
        return {"view": self}

    # Buttons and menus are kept by name and reused when a view rebuilds itself.
    # discord.py routes a press by custom ID to the item it stored last, and
    # drops the press if that item has left its view -- which would happen to
    # anyone pressing a button just as a live view redraws.

    def _part(self, name: str, kind: type[discord.ui.Item[Any]]) -> Any:
        item = self._parts.get(name)
        if item is None:
            item = self._parts[name] = kind(custom_id=f"{self.id}:{name}")  # type: ignore[call-arg]
        return item

    def add_button(
        self,
        name: str,
        callback: Callback,
        label: str | None = None,
        *,
        emoji: str | None = None,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        row: int | None = None,
        disabled: bool = False,
    ) -> None:
        item: discord.ui.Button[Any] = self._part(name, discord.ui.Button)
        item.label = label[:80] if label else None
        item.emoji = emoji
        item.style = style
        item.row = row
        item.disabled = disabled
        item.callback = callback  # type: ignore[method-assign, assignment]
        self.add_item(item)

    def add_select(
        self,
        name: str,
        callback: Callable[[discord.Interaction, str], Awaitable[None]],
        placeholder: str,
        options: Sequence[discord.SelectOption],
        *,
        row: int | None = None,
    ) -> None:
        """A menu that hands the chosen value to ``callback``; nothing if there are no options."""
        if not options:
            return
        item: discord.ui.Select[Any] = self._part(name, discord.ui.Select)
        item.placeholder = placeholder[:150]
        item.options = list(options)[:MAX_OPTIONS]
        item.row = row

        async def chosen(interaction: discord.Interaction) -> None:
            await callback(interaction, interaction.data["values"][0])  # type: ignore[index, typeddict-item]

        item.callback = chosen  # type: ignore[method-assign]
        self.add_item(item)

    def add_link(self, label: str, url: str | None, *, emoji: str | None = "📱", row: int | None = None) -> None:
        item = link_button(label, url, emoji=emoji, row=row)
        if item is not None:
            self.add_item(item)

    async def show(self, interaction: discord.Interaction) -> None:
        """Draw this view on ``interaction``'s message, replacing what that showed.

        That is the message a pressed button is on, or the new one if the
        interaction was deferred with ``thinking=True``.
        """
        self.timeout = self._idle_timeout
        if interaction.response.is_done():
            await interaction.edit_original_response(**self.render())
        else:
            await interaction.response.edit_message(**self.render())
        self.drawn_by(interaction)

    async def send(self, interaction: discord.Interaction) -> None:
        """Draw this view as a new message only the user sees."""
        content = {key: value for key, value in self.render().items() if value is not None}
        message = await interaction.followup.send(ephemeral=True, wait=True, **content)
        self._drawn(message.edit)

    def drawn_by(self, interaction: discord.Interaction) -> None:
        """This view is now on ``interaction``'s message."""
        self._drawn(interaction.edit_original_response)

    def _drawn(self, edit: Callable[..., Awaitable[Any]]) -> None:
        self._edit = edit
        self._editable_until = time.monotonic() + self.EDITABLE_FOR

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
        if self._edit is not None:
            with suppress(discord.HTTPException):
                await self._edit(view=self)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item[Any]) -> None:
        await reply_error(interaction, error)


async def open_below(interaction: discord.Interaction, screen: Awaitable[OwnerView]) -> None:
    """Answer a press or a form with another screen, in a new message only the user sees."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    await (await screen).show(interaction)


class OwnerModal(discord.ui.Modal):
    """A form whose errors reach the user."""

    def __init__(self, title: str) -> None:
        # Shorter than the timeout of the view it was opened from, which it may redraw.
        super().__init__(title=title[:45], timeout=540)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:  # type: ignore[override]
        await reply_error(interaction, error)


class LiveView(OwnerView):
    """Realtime data: refreshed on request, when a press finds it old, or by itself for a while."""

    STALE_AFTER = 30.0
    LIVE_EVERY = 20.0
    # Within both the view timeout and the 15 minutes an interaction can be edited.
    LIVE_FOR = 9 * 60.0

    def __init__(self, rider: Rider) -> None:
        super().__init__(rider.id)
        self.rider = rider
        self.bot = rider.bot
        self.language = rider.language
        self.loaded_at = time.monotonic()
        self._live: asyncio.Task[None] | None = None
        self._halt = asyncio.Event()

    @property
    def transit(self) -> TransitData:
        return self.rider.transit

    @property
    def is_live(self) -> bool:
        return self._live is not None

    async def load(self, *, force: bool = False) -> None:
        """Fetch the data :meth:`render` shows.

        If the rider moves on to something else meanwhile, what was fetched has
        to be dropped: a live update must not take them back.
        """
        raise NotImplementedError

    async def redraw(self, interaction: discord.Interaction, *, force: bool = False) -> None:
        """Answer a press by redrawing, first fetching newer data if ours is old."""
        if force or time.monotonic() - self.loaded_at > self.STALE_AFTER:
            if not interaction.response.is_done():
                await interaction.response.defer()
            try:
                await self._reload()
            except BusAPIError:
                if force:
                    raise
        await self.show(interaction)

    async def _reload(self) -> None:
        await self.load(force=True)
        self.loaded_at = time.monotonic()

    def add_refresh_buttons(self, row: int) -> None:
        self.add_button("refresh", self._on_refresh, t(self.language, "common.refresh"), emoji="🔄", row=row,
                        style=discord.ButtonStyle.primary)
        self.add_button(
            "live", self._on_live, t(self.language, "common.live_on" if self.is_live else "common.live_off"),
            emoji="⏱️", row=row, style=discord.ButtonStyle.success if self.is_live else discord.ButtonStyle.secondary,
        )

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.redraw(interaction, force=True)

    async def _on_live(self, interaction: discord.Interaction) -> None:
        if self.is_live:
            await interaction.response.defer()
            self.drawn_by(interaction)
            self.stop_live()  # The updater redraws once as it ends.
            return
        # One per person, so forgotten ones do not add up.
        previous = self.bot.live_views.get(self.owner_id)
        if previous is not None:
            previous.stop_live()
        self.bot.live_views[self.owner_id] = self
        self._halt.clear()
        self._live = asyncio.create_task(self._keep_live(), name=f"live-view-{self.id}")
        await self.redraw(interaction)

    def stop_live(self) -> None:
        self._halt.set()

    def step_aside(self) -> None:
        """Leave the message to something else until :meth:`show` is called again."""
        self._edit = None
        self.stop_live()

    async def _keep_live(self) -> None:
        stop_at = time.monotonic() + self.LIVE_FOR
        try:
            while (left := stop_at - time.monotonic()) > 0:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._halt.wait(), min(self.LIVE_EVERY, left))
                if self._halt.is_set():
                    break
                try:
                    await self._reload()
                except BusAPIError as exc:
                    log.info("live update skipped: %s", exc)
                    continue
                if not self._halt.is_set():
                    await self._redraw_unprompted()
        except discord.HTTPException:
            pass  # The message is gone or can no longer be edited.
        except Exception:
            log.exception("live update stopped")
        finally:
            self._live = None
            if self.bot.live_views.get(self.owner_id) is self:
                del self.bot.live_views[self.owner_id]
        with suppress(discord.HTTPException):
            await self._redraw_unprompted()

    async def _redraw_unprompted(self) -> None:
        # A finished view's message may already show something else.
        if self._edit is not None and not self.is_finished():
            # Every edit restarts the idle timeout. It has to run out while the
            # message can still be edited, or dead buttons would keep looking alive.
            self.timeout = max(1.0, self._editable_until - time.monotonic())
            await self._edit(**self.render())

    def stop(self) -> None:
        self.stop_live()
        super().stop()


class Pages:
    """Previous/next buttons for a list, shown only when there is more than one page."""

    def __init__(self, per_page: int) -> None:
        self.per_page = per_page
        self.index = 0

    def of(self, items: Sequence[Any]) -> Sequence[Any]:
        self.index = max(0, min(self.index, self.count(items) - 1))
        return items[self.index * self.per_page:(self.index + 1) * self.per_page]

    def count(self, items: Sequence[Any]) -> int:
        return page_count(len(items), self.per_page)

    def label(self, language: str, items: Sequence[Any]) -> str:
        return t(language, "common.page", page=self.index + 1, pages=self.count(items))

    def add_buttons(self, view: OwnerView, items: Sequence[Any], redraw: Callback, *, row: int) -> None:
        pages = self.count(items)
        if pages < 2:
            return

        def turn(step: int) -> Callback:
            async def turned(interaction: discord.Interaction) -> None:
                self.index += step
                await redraw(interaction)

            return turned

        # No labels: the page number is in the footer, and a phone fits few words per row.
        view.add_button("previous", turn(-1), emoji="◀️", row=row, disabled=self.index <= 0)
        view.add_button("next", turn(1), emoji="▶️", row=row, disabled=self.index >= pages - 1)


class ChoicePrompt(OwnerView):
    """Asks for one of some options and lets a command wait for the answer."""

    def __init__(self, owner_id: int, language: str, text: str, options: Sequence[discord.SelectOption], *,
                 placeholder: str) -> None:
        super().__init__(owner_id, timeout=180)
        self.language = language
        self.text = text
        self.options = list(options)
        self.placeholder = placeholder
        self.pages = Pages(MAX_OPTIONS)
        self.value: str | None = None

    def render(self) -> dict[str, Any]:
        self.clear_items()
        self.add_select("choice", self._on_choice, self.placeholder, self.pages.of(self.options), row=0)
        self.pages.add_buttons(self, self.options, self.show, row=1)
        self.add_button("cancel", self._on_cancel, t(self.language, "common.cancel"), row=1)
        return {"content": self.text, "embed": None, "view": self}

    async def _on_choice(self, interaction: discord.Interaction, value: str) -> None:
        self.value = value
        label = next(option.label for option in self.options if option.value == value)
        await interaction.response.edit_message(content=f"✅ {label}", view=None)
        self.stop()

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(content=t(self.language, "common.cancelled"), view=None)
        self.stop()

    async def on_timeout(self) -> None:
        """Left to :func:`ask`, whose caller may be about to use the message again."""


async def ask(rider: Rider, interaction: discord.Interaction, text: str, options: Sequence[discord.SelectOption], *,
              placeholder: str) -> str | None:
    """Let the user pick on ``interaction``'s (deferred) response. None if they cancel or never do."""
    prompt = ChoicePrompt(rider.id, rider.language, text, options, placeholder=placeholder)
    await prompt.show(interaction)
    timed_out = await prompt.wait()
    if timed_out:
        with suppress(discord.HTTPException):
            await interaction.edit_original_response(content=t(rider.language, "common.timed_out"), view=None)
    return prompt.value


class LinkPrompt(OwnerView):
    """"Link account" right where a missing link got in the way."""

    def __init__(self, owner_id: int, language: str) -> None:
        super().__init__(owner_id)
        self.language = language
        self.add_button("link", self._on_link, t(language, "link.start"), emoji="🔗", style=discord.ButtonStyle.primary)

    async def _on_link(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await send_link_request(interaction, self.language)


async def send_link_request(interaction: discord.Interaction, language: str) -> None:
    """A one-time link for approving the bot on the YABus website, on a deferred ephemeral response."""
    api = interaction.client.api  # type: ignore[attr-defined]
    request = await api.create_link_request(interaction.user.id, interaction.user.name)
    embed = discord.Embed(
        title=t(language, "link.title"),
        description=t(language, "link.body", expires=discord_time(request.get("expires_at"))),
        color=EMBED_COLOR,
    )
    view = discord.ui.View()
    approve = link_button(t(language, "link.button"), request.get("url"), emoji="🔗")
    if approve is not None:
        view.add_item(approve)
    # Ephemeral: the code is personal and single-use.
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)
