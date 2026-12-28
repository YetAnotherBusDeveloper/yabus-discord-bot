"""A small async TTL cache with single-flight loading.

Autocomplete fires on every keystroke and several users often look at the
same route, so short-lived caching keeps the bot well inside BusAPI's rate
limits without storing anything personal for long.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")

_PURGE_INTERVAL = 60.0


@dataclass(slots=True)
class _Entry:
    value: Any
    fresh_until: float
    kept_until: float


class TTLCache:
    def __init__(self, *, max_entries: int = 1024, clock: Callable[[], float] = time.monotonic) -> None:
        self._entries: OrderedDict[Hashable, _Entry] = OrderedDict()
        self._inflight: dict[Hashable, asyncio.Task[Any]] = {}
        self._max_entries = max_entries
        self._clock = clock
        self._next_purge = 0.0

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: Hashable) -> Any | None:
        entry = self._entries.get(key)
        if entry is None or entry.fresh_until <= self._clock():
            return None
        self._entries.move_to_end(key)
        return entry.value

    def get_stale(self, key: Hashable) -> Any | None:
        """An expired value still kept as a fallback (see ``keep_stale``)."""
        entry = self._entries.get(key)
        return entry.value if entry is not None and entry.kept_until > self._clock() else None

    def set(self, key: Hashable, value: Any, ttl: float, *, keep_stale: float = 0.0) -> None:
        now = self._clock()
        self._entries[key] = _Entry(value, now + ttl, now + ttl + keep_stale)
        self._entries.move_to_end(key)
        if now >= self._next_purge:
            # Expired snapshots can be large; do not wait for the LRU to reach them.
            self._next_purge = now + _PURGE_INTERVAL
            for old in [k for k, entry in self._entries.items() if entry.kept_until <= now]:
                del self._entries[old]
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def invalidate(self, key: Hashable) -> None:
        self._entries.pop(key, None)

    async def get_or_load(
        self,
        key: Hashable,
        ttl: float,
        loader: Callable[[], Awaitable[T]],
        *,
        keep_stale: float = 0.0,
        stale_if: Callable[[Exception], bool] = lambda exc: False,
    ) -> T:
        """The cached value, or ``loader()``'s, loaded once however many callers wait.

        The load runs in its own task: a caller that gives up (autocomplete has
        three seconds) neither cancels it for the others nor wastes it -- the
        next keystroke finds the result. When it fails in a way ``stale_if``
        accepts, a value kept by ``keep_stale`` is returned instead.
        """
        cached = self.get(key)
        if cached is not None:
            return cached
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._load(key, ttl, loader, keep_stale))
            self._inflight[key] = task
            task.add_done_callback(lambda done: self._finished(key, done))
        try:
            return await asyncio.shield(task)
        except Exception as exc:
            stale = self.get_stale(key) if stale_if(exc) else None
            if stale is None:
                raise
            return stale

    async def _load(self, key: Hashable, ttl: float, loader: Callable[[], Awaitable[Any]], keep_stale: float) -> Any:
        value = await loader()
        self.set(key, value, ttl, keep_stale=keep_stale)
        return value

    def _finished(self, key: Hashable, task: asyncio.Task[Any]) -> None:
        self._inflight.pop(key, None)
        if not task.cancelled():
            task.exception()  # Mark it retrieved: every waiter may have given up.
