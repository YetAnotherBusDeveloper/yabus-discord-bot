import asyncio
import time

import httpx
import pytest

from yabus_bot import lookup
from yabus_bot.busapi import BusAPIClient
from yabus_bot.search import RouteChoice, StopPlace

from .fakes import USER
from .world import TOKEN, World, run, running_bot, suggest


@pytest.fixture
async def world():
    return World()


@pytest.fixture
async def bot(world):
    async with running_bot(world) as bot:
        yield bot


def labels(choices):
    return [choice.name for choice in choices]


def values(choices):
    return [choice.value for choice in choices]


async def test_route_suggestions_work_before_and_while_typing(world, bot):
    assert await suggest(bot, "bus route", "route", "") == []  # Nothing is known about them yet.
    assert values(await suggest(bot, "bus route", "route", "307"))[:3] == ["TPE1", "TPE2", "TPE3"]
    await run(bot, "bus route", route="TXG307")
    world.favorites = {"groups": {"通勤": [{"type": "boarding", "routeId": "TPE3", "routeName": "307西藏往撫遠街", "stopName": "西門"}]}}
    bot.transit.cache.invalidate(("favorites", USER))
    assert labels(await suggest(bot, "bus route", "route", "")) == ["🕘 307｜台中市｜去程", "⭐ 307西藏往撫遠街｜台北市"]
    # Having looked at Taichung, its 307 comes first.
    assert values(await suggest(bot, "bus route", "route", "307"))[0] == "TXG307"


async def test_familiar_routes_stand_in_while_busapi_is_down(world, bot):
    await run(bot, "bus route", route="TPE1")
    world.down.add("/routes")
    assert values(await suggest(bot, "bus route", "route", "莒光")) == ["TPE1"]
    assert await suggest(bot, "bus route", "route", "300") == []


async def test_stop_suggestions_also_offer_each_city(bot):
    choices = await suggest(bot, "bus stop", "name", "西門")
    assert values(choices)[:2] == ["TPE:西門", "NWT:西門"]
    assert labels(choices)[2] == "🔎 在台北市找「西門」" and choices[2].value == "台北市 西門"
    # Not when a city was typed anyway.
    assert values(await suggest(bot, "bus stop", "name", "台北 西門")) == ["TPE:西門"]


async def test_per_city_suggestions_need_no_answer_from_busapi(world, bot):
    world.down.add("/stops/search")
    choices = await suggest(bot, "bus stop", "name", "西門")
    assert choices[0].value == "台北市 西門" and len(choices) == 22
    world.down.clear()
    interaction = await run(bot, "bus stop", name=choices[0].value)
    assert interaction.embed.title == "🚏 西門｜台北市"


async def test_the_other_end_of_a_trip_hints_at_the_city(world, bot):
    for origin in ("TXG:臺中車站", "台中市 臺中車站"):
        bot.transit.cache._entries.clear()
        await suggest(bot, "bus between", "dest", "館", **{"from": origin})
        assert world.requests[-2].url.params["cities"] == "TXG"


async def test_either_end_of_a_ride_can_be_every_stop_of_that_name(world, bot):
    def rename(routeid, *names):
        path = world.routes[routeid]["paths"][0]
        path["stops"] = [{**stop, "name": name} for stop, name in zip(path["stops"], names, strict=False)]

    rename("TXG300", "臺中車站(臺灣大道)", "科博館(專用道)", "靜宜大學")
    rename("TXG307", "臺中車站(D月台)", "科博館", "靜宜大學")
    choices = await suggest(bot, "bus between", "origin", "臺中車站")
    assert (labels(choices)[0], values(choices)[0]) == ("🚏 所有含「臺中車站」的站牌｜台中市", "台中市 臺中車站")
    assert {"TXG:臺中車站(臺灣大道)", "TXG:臺中車站(D月台)"} <= set(values(choices))
    with_city = await suggest(bot, "bus between", "dest", "台中 科博")
    assert (labels(with_city)[0], values(with_city)[0]) == ("🚏 所有含「科博」的站牌｜台中市", "台中市 科博")
    shown = await run(bot, "bus between", origin=values(choices)[0], dest="台中市 科博館")
    assert shown.embed.title == "臺中車站 → 科博館｜台中市"
    # Where exactly to get on and off differs, so each line says.
    assert "臺中車站(臺灣大道) ・ 到 **科博館(專用道)**：1 站" in shown.embed.description
    assert "臺中車站(D月台) ・ 到 **科博館**：1 站" in shown.embed.description
    # If it does not, the title does.
    shown = await run(bot, "bus between", origin=values(choices)[0], dest="台中市 專用道")
    assert shown.embed.title == "臺中車站(臺灣大道) → 科博館(專用道)｜台中市" and "到 **" not in shown.embed.description
    # A board is about one stop.
    assert values(await suggest(bot, "bus stop", "name", "臺中車站"))[0].startswith("TXG:")


async def test_stop_suggestions_follow_the_route_typed_or_picked(bot):
    picked = await suggest(bot, "remind add", "stop", "", route="TXG300")
    typed = await suggest(bot, "remind add", "stop", "", route="台中 300")
    assert values(picked) == values(typed) == ["0:T1", "0:T2", "0:T3", "1:U1", "1:U2", "1:U3"]
    assert labels(picked)[0] == "1. 臺中車站（往 靜宜大學）"
    assert values(await suggest(bot, "remind add", "stop", "科博", route="TXG300")) == ["0:T2", "1:U2"]
    assert values(await suggest(bot, "bus route", "stop", "", route="TXG300", direction=1)) == ["1:U1", "1:U2", "1:U3"]
    assert values(await suggest(bot, "track", "dest", "", route="TXG300", board="0:T2")) == ["0:T3"]
    assert await suggest(bot, "remind add", "stop", "", route="307") == []  # Which 307?
    assert await suggest(bot, "remind add", "stop", "") == []


async def test_directions_are_named_after_where_they_go(bot):
    assert labels(await suggest(bot, "bus route", "direction", "", route="TXG300")) == ["往 靜宜大學", "往 臺中車站"]
    assert labels(await suggest(bot, "bus route", "direction", "", route="TXG307")) == ["去程"]
    assert labels(await suggest(bot, "bus route", "direction", "", route="TPE1", locale="en-US")) == ["to Fuyuan St."]


async def test_favorites_tell_where_a_rider_is_after_a_restart(world, bot):
    world.favorites = {"groups": {"家": [{"type": "station", "provider": "tcc", "stationName": "科博館"}]}}
    assert values(await suggest(bot, "bus route", "route", "307"))[0] == "TXG307"
    assert labels(await suggest(bot, "bus stop", "name", "")) == ["⭐ 科博館｜台中市"]


@pytest.mark.parametrize(("command", "option", "expected"), [
    ("bus route", "route", ["🕘 307"]), ("bus stop", "name", ["🕘 307號公車站｜台北市"]), ("youbike", "query", []),
    ("remind delete", "reminder", []), ("track", "device", []),
])
async def test_suggestions_come_in_time_however_slow_busapi_is(monkeypatch, bot, command, option, expected):
    """Discord drops them after three seconds, so what they look up shares one deadline."""

    async def hang(request):
        await asyncio.sleep(30)

    monkeypatch.setattr(lookup, "SUGGEST_WITHIN", 0.3)
    monkeypatch.setattr(lookup, "FAVORITES_WITHIN", 0.2)
    bot.api = bot.transit.api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(hang))
    # Known from before, though not from which city: that is another question to BusAPI.
    bot.recent.add_route(USER, RouteChoice("INT1", "307"))
    bot.recent.add_stop(USER, StopPlace("307號公車站", "TPE"))
    bot.recent._users[USER].regions.clear()
    started = time.monotonic()
    found = labels(await suggest(bot, command, option, "307"))
    assert time.monotonic() - started < 0.45
    assert [name for name in found if name.startswith("🕘")] == [f"{name}｜公路客運" if name == "🕘 307" else name for name in expected]
    await bot.api.aclose()


async def test_times_can_be_typed_without_a_colon(bot):
    assert values(await suggest(bot, "remind add", "start", "0730"))[0] == "07:30"
    assert values(await suggest(bot, "remind add", "start", "745"))[0] == "07:45"
    assert values(await suggest(bot, "remind add", "end", "8")) == ["08:00", "08:30"]
    assert "07:00" in values(await suggest(bot, "remind add", "start", ""))


async def test_bike_suggestions_need_a_city_from_somewhere(bot):
    assert await suggest(bot, "youbike", "query", "西門") == []
    assert values(await suggest(bot, "youbike", "query", "西門", city="Taipei")) == ["捷運西門站"]
    assert values(await suggest(bot, "youbike", "query", "台北 西門")) == ["捷運西門站"]
    bot.recent.add_stop(USER, StopPlace("西門", "TPE"))
    assert labels(await suggest(bot, "youbike", "query", "ximen", locale="en-US")) == ["MRT Ximen"]
