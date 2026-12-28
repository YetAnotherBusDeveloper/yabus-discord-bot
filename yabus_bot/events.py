"""Delivers BusAPI outbox events to Discord.

BusAPI queues ``arrival_reminder``, ``arrival_reminder_expired`` and
``trip_request_status`` events for the bot. The bot long-polls them (no
inbound HTTP endpoint to expose or secure), delivers each one, and acks it:
delivered, failed-but-retryable, or failed permanently (for example Discord
50007 "cannot send messages to this user" or 50278 "no mutual guilds"), which
BusAPI records on the reminder so the user can see why nothing arrived.

Trip status updates edit the ephemeral ``/track`` response while its
interaction token is valid (15 minutes; we stop at 14). Afterwards only final
outcomes are sent, by DM.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Protocol

import discord

from . import applinks
from .busapi import BusAPIClient, BusAPIError
from .embeds import reminder_expired_embed, reminder_fired_embed, trip_embed
from .i18n import ZH, t
from .views.stops import StopNowButton

log = logging.getLogger(__name__)

TERMINAL_TRIP_STATUSES = frozenset({"started", "declined", "failed", "cancelled", "expired", "superseded"})
# Interaction tokens last 15 minutes; leave a safety margin.
INTERACTION_EDIT_WINDOW = 14 * 60
PERMANENT_DISCORD_CODES = frozenset({50007, 50278, 10013})


class DeliveryError(Exception):
    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass
class _Tracked:
    interaction: Any
    language: str
    created: float


class TripInteractionRegistry:
    """In-memory map of trip request ID -> the /track interaction to edit."""

    def __init__(self, *, clock: Any = time.monotonic, max_entries: int = 2000) -> None:
        self._items: OrderedDict[str, _Tracked] = OrderedDict()
        self._clock = clock
        self._max_entries = max_entries

    def remember(self, request_id: str, interaction: Any, language: str) -> None:
        self._items[request_id] = _Tracked(interaction, language, self._clock())
        self._items.move_to_end(request_id)
        while len(self._items) > self._max_entries:
            self._items.popitem(last=False)

    def get(self, request_id: str) -> _Tracked | None:
        tracked = self._items.get(request_id)
        if tracked is None:
            return None
        expired = self._clock() - tracked.created > INTERACTION_EDIT_WINDOW
        is_expired = getattr(tracked.interaction, "is_expired", None)
        if expired or (callable(is_expired) and is_expired()):
            self._items.pop(request_id, None)
            return None
        return tracked

    def forget(self, request_id: str) -> None:
        self._items.pop(request_id, None)

    def __contains__(self, request_id: str) -> bool:
        return request_id in self._items


class UserLanguages:
    """Remembers each user's last Discord client language for DMs (memory only)."""

    def __init__(self, max_entries: int = 20000) -> None:
        self._items: OrderedDict[int, str] = OrderedDict()
        self._max_entries = max_entries

    def record(self, user_id: int, language: str) -> None:
        self._items[user_id] = language
        self._items.move_to_end(user_id)
        while len(self._items) > self._max_entries:
            self._items.popitem(last=False)

    def get(self, user_id: int) -> str:
        return self._items.get(user_id, ZH)


class Sink(Protocol):
    async def dm(self, user_id: int, *, embed: discord.Embed, view: discord.ui.View | None) -> None: ...

    async def edit_interaction(self, interaction: Any, *, embed: discord.Embed, view: discord.ui.View | None) -> None: ...


class DiscordSink:
    def __init__(self, client: discord.Client) -> None:
        self.client = client

    async def dm(self, user_id: int, *, embed: discord.Embed, view: discord.ui.View | None) -> None:
        try:
            user = self.client.get_user(user_id) or await self.client.fetch_user(user_id)
            kwargs: dict[str, Any] = {"embed": embed}
            if view is not None:
                kwargs["view"] = view
            await user.send(**kwargs)
        except discord.HTTPException as exc:
            raise classify_discord_error(exc) from exc

    async def edit_interaction(self, interaction: Any, *, embed: discord.Embed, view: discord.ui.View | None) -> None:
        try:
            await interaction.edit_original_response(embed=embed, view=view)
        except discord.HTTPException as exc:
            raise classify_discord_error(exc) from exc


def classify_discord_error(exc: discord.HTTPException) -> DeliveryError:
    code = getattr(exc, "code", 0) or 0
    status = getattr(exc, "status", 0) or 0
    permanent = code in PERMANENT_DISCORD_CODES or status in {400, 403, 404}
    return DeliveryError(f"discord {code or status}: {getattr(exc, 'text', '') or exc}"[:280], permanent=permanent)


def _link_view(language: str, url: str | None) -> discord.ui.View | None:
    if not url:
        return None
    # No timeout: there is nothing to wait for, and one would unregister StopNowButton.
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label=t(language, "common.open_app"), url=url, emoji="📱"))
    return view


def _reminder_view(language: str, url: str | None, payload: dict[str, Any]) -> discord.ui.View | None:
    view = _link_view(language, url)
    routeid, pathid, stopid = payload.get("routeid"), payload.get("pathid"), payload.get("stopid")
    if routeid is not None and pathid is not None and stopid is not None:
        view = view or discord.ui.View(timeout=None)
        view.add_item(StopNowButton(language, str(routeid), int(pathid), str(stopid)))
    return view


class EventDispatcher:
    def __init__(self, sink: Sink, registry: TripInteractionRegistry, languages: UserLanguages, *, app_base: str) -> None:
        self.sink = sink
        self.registry = registry
        self.languages = languages
        self.app_base = app_base

    async def deliver(self, event: dict[str, Any]) -> None:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        user_id = int(event.get("discord_user_id") or 0)
        if not user_id:
            raise DeliveryError("event without discord_user_id", permanent=True)
        language = self.languages.get(user_id)
        if kind == "arrival_reminder":
            await self.sink.dm(user_id, embed=reminder_fired_embed(language, payload),
                               view=_reminder_view(language, applinks.absolute(self.app_base, payload.get("app_link")), payload))
        elif kind == "arrival_reminder_expired":
            await self.sink.dm(user_id, embed=reminder_expired_embed(language, payload), view=None)
        elif kind == "trip_request_status":
            await self._deliver_trip(user_id, language, payload)
        else:
            log.info("ignoring unknown event kind %r", kind)

    async def _deliver_trip(self, user_id: int, language: str, payload: dict[str, Any]) -> None:
        request_id = str(payload.get("request_id") or "")
        status = str(payload.get("status") or "")
        terminal = status in TERMINAL_TRIP_STATUSES
        tracked = self.registry.get(request_id)
        if tracked is not None:
            language = tracked.language
            try:
                await self.sink.edit_interaction(
                    tracked.interaction,
                    embed=trip_embed(language, payload),
                    # Final states drop the Cancel button; keep the app link.
                    view=_link_view(language, applinks.absolute(self.app_base, payload.get("app_link"))) if terminal else discord.utils.MISSING,
                )
                if terminal:
                    self.registry.forget(request_id)
                return
            except DeliveryError:
                log.info("could not edit /track response for %s; falling back to DM", request_id)
                self.registry.forget(request_id)
        if not terminal:
            # Progress updates are only worth showing in place; skip the DM.
            return
        if status in {"cancelled", "superseded"}:
            return  # The user did that themselves.
        await self.sink.dm(user_id, embed=trip_embed(language, payload), view=None)


class EventPoller:
    def __init__(self, api: BusAPIClient, dispatcher: EventDispatcher, *, wait: float = 20.0,
                 max_backoff: float = 60.0, sleep: Any = asyncio.sleep) -> None:
        self.api = api
        self.dispatcher = dispatcher
        self.wait = wait
        self.max_backoff = max_backoff
        self._sleep = sleep
        self._task: asyncio.Task[None] | None = None
        self._failures = 0

    async def run_once(self) -> dict[str, int]:
        batch = await self.api.lease_events(wait=self.wait)
        delivered: list[int] = []
        failed: list[dict[str, Any]] = []
        for event in batch.events:
            event_id = int(event["id"])
            try:
                await self.dispatcher.deliver(event)
            except DeliveryError as exc:
                failure = {"error": str(exc)[:290], "permanent": exc.permanent}
            except Exception as exc:  # noqa: BLE001 - one bad event must not stop the loop
                log.exception("event %s delivery crashed", event_id)
                failure = {"error": f"bot error: {type(exc).__name__}", "permanent": False}
            else:
                delivered.append(event_id)
                continue
            if "attempt" in event:
                # Otherwise BusAPI takes this for the first attempt's failure and
                # ignores it from the second one on.
                failure["attempt"] = event["attempt"]
            failed.append({"id": event_id, **failure})
        if delivered or failed:
            await self.api.ack_events(delivered=delivered, failed=failed)
        return {"delivered": len(delivered), "failed": len(failed)}

    def backoff_seconds(self) -> float:
        return min(self.max_backoff, 2.0 ** min(self._failures, 6))

    async def run_forever(self) -> None:
        while True:
            try:
                await self.run_once()
                self._failures = 0
            except asyncio.CancelledError:
                raise
            except BusAPIError as exc:
                self._failures += 1
                level = logging.ERROR if exc.status in {401, 403} else logging.WARNING
                log.log(level, "event poll failed (%s); retrying in %.0fs", exc, self.backoff_seconds())
                await self._sleep(self.backoff_seconds())
            except Exception:  # noqa: BLE001
                self._failures += 1
                log.exception("event poll crashed; retrying in %.0fs", self.backoff_seconds())
                await self._sleep(self.backoff_seconds())

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self.run_forever(), name="yabus-event-poller")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
