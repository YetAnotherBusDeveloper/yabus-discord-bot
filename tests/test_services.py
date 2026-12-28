import asyncio
from datetime import datetime

import httpx
import pytest

from yabus_bot import services
from yabus_bot.busapi import BusAPIClient, BusAPIError
from yabus_bot.formatting import TAIPEI
from yabus_bot.search import RouteChoice, StopPlace
from yabus_bot.services import StopCall, TransitData, by_arrival, favorite_estimate, favorite_stop, within

from .world import TOKEN, World


@pytest.fixture
async def world():
    return World()


@pytest.fixture
async def transit(world):
    api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(world))
    yield TransitData(api)
    await api.aclose()


async def test_lookups_count_against_the_person_asking_but_are_shared(world, transit):
    await transit.as_user(1).load_route("TPE1")
    assert {request.headers["x-yabus-discord-user"] for request in world.requests} == {"1"}
    before = len(world.requests)
    await transit.as_user(2).load_route("TPE1")
    assert len(world.requests) == before


async def test_without_a_service_token_lookups_stay_anonymous(world):
    api = BusAPIClient("https://busapi.test", transport=httpx.MockTransport(world))
    await TransitData(api, user=1).load_route("TPE1")
    assert all("x-yabus-discord-user" not in request.headers for request in world.requests)
    await api.aclose()


async def test_routes_are_found_by_number_city_and_either_spelling_of_tai(world, transit):
    assert [choice.routeid for choice in await transit.find_routes("307", ("TXG",))][0] == "TXG307"
    assert [choice.routeid for choice in await transit.find_routes("台中300")] == ["TXG300"]
    assert "/cities/TXG/routes" in world.paths()
    world.routes["TPE8"] = {**world.routes["NWT9"], "name": "臺北幹線"}
    assert [choice.routeid for choice in await transit.find_routes("台北幹線")] == ["TPE8"]


async def test_the_riders_city_is_searched_first_and_alone_if_that_is_enough(world, transit):
    transit.ENOUGH_PLACES = 1
    places = await transit.find_places("西門", ("NWT",))
    assert [place.value for place in places] == ["NWT:西門"]
    assert [request.url.params.get("cities") for request in world.requests] == ["NWT"]


async def test_the_whole_country_is_searched_when_the_riders_city_has_little(world, transit):
    places = await transit.find_places("科博館", ("TPE",))
    assert [place.value for place in places] == ["TXG:科博館"]
    assert [request.url.params.get("cities") for request in world.requests] == ["TPE", None]
    # And a city that turns out to be part of the name does not get in the way.
    world.routes["TXG300"]["paths"][0]["stops"][1]["name"] = "台北 風味館"
    assert [place.name for place in await transit.find_places("台北 風味館")] == ["台北 風味館"]


async def test_a_slow_nationwide_search_does_not_hold_up_what_is_there(world):
    async def slow(request):
        if "cities" not in request.url.params:
            await asyncio.sleep(5)
        return world(request)

    api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(slow))
    transit = TransitData(api, user=1)
    transit.NATIONWIDE_WITHIN = 0.01
    assert [place.value for place in await transit.find_places("西門", ("NWT",))] == ["NWT:西門"]
    await api.aclose()


async def test_a_stop_board_covers_neighbouring_cities_soonest_first(transit):
    board = await transit.stop_board(StopPlace("西門", "TPE"))
    assert {call.routeid for call in board.calls} == {"TPE1", "TPE2", "TPE3", "NWT9"}
    assert [call.eta for call in board.calls] == sorted(call.eta for call in board.calls)
    assert board.realtime and not board.partial
    assert board.place.lat and board.place.name_en == "Stop 西門"  # Known by name only before.


async def test_a_stop_board_survives_without_neighbours_or_realtime(world, transit):
    transit.COMPLETE_WITHIN = 0.2

    def handler(request):
        if request.url.params.get("cities", "").startswith("NWT") or "batchroutes" in request.url.path:
            return httpx.Response(503, json={})
        return world(request)

    transit.api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(handler))
    board = await transit.stop_board(StopPlace("西門", "TPE"))
    assert {call.routeid for call in board.calls} == {"TPE1", "TPE2", "TPE3"}
    assert board.partial and not board.realtime
    await transit.api.aclose()


async def test_big_interchanges_are_completed_from_the_station_lookup(world, transit):
    looked_up = []

    def handler(request):
        params = request.url.params
        if request.url.path.endswith("/stops/search") and (params["query"], params["cities"]) == ("西門", "TPE"):
            row = world.search_stops("西門", ["TPE"])[0]
            return httpx.Response(200, json=[{**row, "routeid": f"TPE1{number:03d}"} for number in range(100)])
        if request.url.path.endswith("/stations/resolve"):
            looked_up.append(request)
            return httpx.Response(200, json={"sides": [{"lat": 25.08, "lon": 121.5, "routes": [
                {"routeid": "TPE1000", "pathid": 0, "stopid": "A4", "route_name": "0"},
                {"routeid": "TPE2", "pathid": 1, "stopid": "B3", "route_name": "307莒光往板橋前站", "path_name": "板橋前站",
                 "seq": 3},
            ]}]})
        if "batchroutes" in request.url.path:
            return httpx.Response(200, json={"routes": {}})
        return world(request)

    transit.api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(handler))
    board = await transit.stop_board(StopPlace("西門", "TPE"))
    assert len(board.calls) == 101 and not board.partial
    assert sum(call.routeid == "TPE2" for call in board.calls) == 1
    # Neither a ride from there nor a live board looks it up again. Typed text also means
    # stops the search had no room for, such as "西門國小", which the station lookup does not know.
    for origin, partial in (("TPE:西門", False), ("台北 西門", True), ("西門", True)):
        ride = await transit.direct(origin, "TPE:板橋前站", "TPE")
        assert [call.routeid for call in ride.calls] == ["TPE2"] and ride.partial == partial
    assert len(looked_up) == 1
    await transit.api.aclose()


async def test_a_slow_station_lookup_does_not_hold_up_the_board(world, transit):
    async def handler(request):
        if request.url.path.endswith("/stations/resolve"):
            await asyncio.sleep(5)
        if request.url.path.endswith("/stops/search") and request.url.params["cities"] == "TPE":
            return httpx.Response(200, json=world.search_stops("西門", ["TPE"])[:1] * 100)
        return world(request)

    transit.api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(handler))
    transit.COMPLETE_WITHIN = 0.2
    board = await transit.stop_board(StopPlace("西門", "TPE"))
    assert board.calls and board.partial
    await transit.api.aclose()


@pytest.mark.parametrize(("last", "board_partial"), [("西門", True), ("西門國小", False)])
async def test_a_neighbouring_city_with_no_room_left_is_not_passed_off_as_complete(world, transit, last, board_partial):
    def handler(request):
        cities = request.url.params.get("cities", "").split(",")
        if request.url.path.endswith("/stops/search") and "NWT" in cities and request.url.params["query"] == "西門":
            row = world.search_stops("西門", ["NWT"])[0]
            rows = [{**row, "routeid": f"NWT1{number:03d}"} for number in range(100)]
            return httpx.Response(200, json=[*rows[:-1], {**rows[-1], "stop_name": last}])
        if "batchroutes" in request.url.path:
            return httpx.Response(200, json={"routes": {}})
        return world(request)

    transit.api = BusAPIClient("https://busapi.test", service_token=TOKEN, transport=httpx.MockTransport(handler))
    # Every "西門" is there if something else follows them; every stop with "西門" in its name never is.
    assert (await transit.stop_board(StopPlace("西門", "TPE"))).partial == board_partial
    assert (await transit.direct("TPE:西門", "TPE:板橋前站", "TPE")).partial == board_partial
    assert (await transit.direct("台北 西門", "TPE:板橋前站", "TPE")).partial
    await transit.api.aclose()


async def test_either_spelling_of_tai_is_searched_for_once(world, transit):
    await transit.stop_board(StopPlace("臺北車站", "TPE"))
    before = len(world.requests)
    assert [place.name for place in await transit.find_places("台北市 台北車站")] == ["臺北車站"]
    assert len(world.requests) == before


async def test_batches_hold_at_most_25_routes_and_fail_one_by_one(transit):
    asked = []

    def handler(request):
        ids = request.url.path.split("/")[-2].split(",")
        asked.append(len(ids))
        if "TPE0" in ids:
            return httpx.Response(503, json={})
        return httpx.Response(200, json={"routes": {routeid: {"paths": []} for routeid in ids}})

    transit.api = BusAPIClient("https://busapi.test", transport=httpx.MockTransport(handler))
    found = await transit.batch_realtime([*(f"TPE{number}" for number in range(60)), "not an id"])
    assert sorted(asked) == [10, 25, 25]
    assert len(found) == 35 and "TPE0" not in found
    await transit.api.aclose()


def test_boards_start_with_the_next_bus_and_end_with_those_that_are_done():
    def call(name, eta=None, message=""):
        return StopCall(name, 0, "A", RouteChoice(name, name), "西門", eta=eta, message=message)

    calls = [
        call("done", message="末班已過"), call("later", message="14:20"), call("waiting", message="尚未發車"), call("unknown"),
        call("overdue", message="13:40"), call("tomorrow", message="05:30"), call("closed", message="交管不停靠"),
        call("next", 900), call("first", 60),
    ]
    now = datetime(2026, 12, 28, 13, 45, tzinfo=TAIPEI).timestamp()
    assert [found.routeid for found in by_arrival(calls, now=now)] == [
        "first", "next", "overdue", "later", "tomorrow", "waiting", "unknown", "closed", "done"]


async def test_direct_routes_with_ride_times(transit):
    found = await transit.direct("TPE:板橋前站", "西門", "TPE")
    assert [(call.routeid, call.stops_between, call.ride) for call in found.calls] == [("TPE1", 3, 180), ("TPE3", 1, 60)]
    assert (await transit.direct("西門", "TPE:板橋前站", "TPE")).calls[0].routeid == "TPE2"
    assert not (await transit.direct("西門", "科博館", "TPE")).calls


async def test_a_ride_back_to_where_a_loop_starts_is_found(world, transit):
    for origin, dest in (("TXG:科博館", "TXG:臺中車站"), ("台中 科博館", "台中車站")):
        found = await transit.direct(origin, dest, "TXG")
        # A search says stop 1 for the station; the loop is back there at stop 4.
        assert {(call.routeid, call.pathid, call.stops_between) for call in found.calls} == {("TXG300", 1, 1), ("TXG307", 0, 2)}
        assert not found.partial
    # Only for the loop: route 300 goes there in its other direction.
    assert [path for path in world.paths() if path.endswith("/stops")] == ["/routes/TXG307/stops"]


async def test_a_loop_that_cannot_be_checked_is_admitted(world, transit, monkeypatch):
    world.down.add("/routes/TXG307")
    found = await transit.direct("TXG:科博館", "TXG:臺中車站", "TXG")
    assert [call.routeid for call in found.calls] == ["TXG300"] and found.partial
    # Nor does one search spend all the requests a rider has.
    world.down.clear()
    world.requests.clear()
    monkeypatch.setattr(services, "DOUBTFUL_ROUTES", 0)
    found = await transit.direct("TXG:科博館", "TXG:臺中車站", "TXG")
    assert [call.routeid for call in found.calls] == ["TXG300"] and found.partial
    assert not [path for path in world.paths() if path.endswith("/stops")]


async def test_routes_outlive_a_busapi_outage(world, transit):
    await transit.route_static("TPE1")
    transit.cache._entries[("static", "TPE1")].fresh_until = 0  # An hour later...
    world.down.add("/routes")
    assert (await transit.route_static("TPE1"))["name"] == "307莒光往撫遠街"
    view = await transit.load_route("TPE1")  # ...and without realtime there are still the stops.
    assert view.paths and not view.paths[0].stops[0].has_realtime
    with pytest.raises(BusAPIError):
        await transit.route_static("TPE2")


async def test_a_route_page_does_not_wait_for_its_extras(world, transit):
    world.alerts["TPE1"] = [{"title": "改道"}]
    page = await transit.route_page("TPE1")
    assert [choice.routeid for choice in page.related] == ["TPE2", "TPE3"] and page.alerts[0]["title"] == "改道"
    world.down |= {"/alerts", "/cities"}
    transit.cache.invalidate(("alerts", "TPE1"))
    transit.cache.invalidate(("routes", "TPE", "307"))
    page = await transit.route_page("TPE1")
    assert page.route.name == "307莒光往撫遠街" and page.related == [] and page.alerts == []


async def test_favorites_are_asked_for_once_and_not_linked_is_remembered(world, transit):
    rider = transit.as_user(5)
    world.linked = False
    for _ in range(3):
        assert await rider.favorites_if_linked() == {}
    assert len(world.requests) == 1
    with pytest.raises(BusAPIError):  # But whoever needs the account is told, and it is checked again.
        await rider.check_account()
    world.linked = True
    await rider.check_account()
    rider.forget_account()
    assert await rider.favorites_if_linked() == {"groups": {}}


async def test_favorite_stops_are_recognised_by_raw_or_app_id(world, transit):
    route = await transit.load_route("TPE1")
    snapshot = world.snapshot("TPE1")
    raw = {"routeId": "TPE1", "pathId": 0, "rawStopId": "A4"}
    from yabus_bot.applinks import stop_id

    hashed = {"routeId": "TPE1", "pathId": 0, "stopId": stop_id("A4")}
    for item in (raw, hashed):
        assert favorite_stop(item, route) == (0, "A4")
        assert 470 <= favorite_estimate(item, snapshot)[0] <= 480
    assert favorite_stop({**raw, "rawStopId": "gone"}, route) is None
    assert favorite_estimate(raw, None) == (None, "", False)


async def test_within_gives_up_on_time_and_on_errors():
    async def fail():
        raise BusAPIError(500, "x", "x")

    assert await within(0.01, asyncio.sleep(1, "late"), "default") == "default"
    assert await within(1, fail(), "default") == "default"
    assert await within(1, asyncio.sleep(0, "value"), "default") == "value"
