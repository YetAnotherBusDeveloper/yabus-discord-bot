import asyncio

import pytest

from yabus_bot.cache import TTLCache


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


async def test_values_expire_and_many_callers_share_one_load():
    clock, calls = Clock(), []
    cache = TTLCache(clock=clock)

    async def load():
        calls.append(1)
        await asyncio.sleep(0)
        return len(calls)

    assert await asyncio.gather(*(cache.get_or_load("k", 10, load) for _ in range(5))) == [1] * 5
    clock.now = 9.9
    assert await cache.get_or_load("k", 10, load) == 1
    clock.now = 10.1
    assert await cache.get_or_load("k", 10, load) == 2


async def test_a_caller_giving_up_neither_cancels_nor_wastes_the_load():
    cache, release = TTLCache(), asyncio.Event()

    async def load():
        await release.wait()
        return "found"

    patient = asyncio.create_task(cache.get_or_load("k", 10, load))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(cache.get_or_load("k", 10, load), 0.01)
    release.set()
    assert await patient == "found"
    assert cache.get("k") == "found"


async def test_failures_are_not_cached_and_old_values_can_stand_in():
    clock = Clock()
    cache = TTLCache(clock=clock)

    async def fail():
        raise ConnectionError("down")

    with pytest.raises(ConnectionError):
        await cache.get_or_load("k", 10, fail)
    cache.set("k", "old", 10, keep_stale=100)
    clock.now = 50
    assert cache.get("k") is None
    assert await cache.get_or_load("k", 10, fail, stale_if=lambda exc: isinstance(exc, ConnectionError)) == "old"
    with pytest.raises(ConnectionError):
        await cache.get_or_load("k", 10, fail)  # Only where the caller accepts old values.
    clock.now = 200
    with pytest.raises(ConnectionError):
        await cache.get_or_load("k", 10, fail, stale_if=lambda exc: True)


def test_expired_entries_do_not_pile_up():
    clock = Clock()
    cache = TTLCache(max_entries=3, clock=clock)
    cache.set("snapshot", "large", 10)
    clock.now = 100
    cache.set("other", 1, 10)
    assert len(cache) == 1
    for key in range(5):
        cache.set(key, key, 10)
    assert len(cache) == 3 and cache.get(4) == 4
