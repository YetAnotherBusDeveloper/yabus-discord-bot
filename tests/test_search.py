from yabus_bot.formatting import build_route_view
from yabus_bot.search import (
    RouteChoice,
    StopPlace,
    best_place,
    best_route,
    choice_of,
    direct_routes,
    doubtful_routes,
    every_call,
    find_stops,
    is_route_id,
    parse_path_stop,
    parse_stop_value,
    rank_routes,
    related_routes,
    return_route,
    rows_at,
    stop_places,
)

from .world import World

WORLD = World()


def choice(routeid):
    return choice_of(build_route_view({"routeid": routeid, **WORLD.routes[routeid]}, None))


def names(choices):
    return [item.routeid for item in choices]


def test_labels_say_what_tells_routes_apart():
    assert choice("TPE1").label("zh-TW") == "307莒光往撫遠街｜台北市"
    assert choice("TXG300").label("zh-TW") == "300｜台中市｜靜宜大學 ↔ 臺中車站"
    # In English four Taipei routes are all "307"; the Chinese name keeps them apart.
    assert choice("TPE1").label("en") == "307 / 307莒光往撫遠街｜Taipei｜to Fuyuan St."
    assert choice("TXG307").label("zh-TW") == "307｜台中市｜去程"  # TDX has no name for this direction.


def test_exact_numbers_come_first_then_the_riders_city():
    everything = [choice(routeid) for routeid in WORLD.routes]
    assert names(rank_routes(everything, "307"))[:4] == ["TPE1", "TPE2", "TPE3", "TXG307"]
    assert names(rank_routes(everything, "307", ("TXG",)))[0] == "TXG307"
    assert names(rank_routes(everything, "300"))[0] == "TXG300"


def test_typed_text_settles_a_route_only_when_it_is_clear():
    candidates = [choice("TPE1"), choice("TPE2"), choice("TPE3"), choice("TXG307")]
    assert best_route(candidates, "307") is None
    assert best_route(candidates, "307", ("TXG",)).routeid == "TXG307"
    assert best_route(candidates, "307", ("TPE",)) is None  # Three of them there.
    assert best_route(candidates, "307莒光往板橋前站").routeid == "TPE2"
    assert best_route([choice("NWT9")], "9").routeid == "NWT9"


def test_related_routes_and_the_way_back():
    taipei = [choice("TPE1"), choice("TPE2"), choice("TPE3"), choice("NWT9")]
    related = related_routes(taipei[0], taipei)
    assert names(related) == ["TPE2", "TPE3"]
    assert return_route(taipei[0], related).routeid == "TPE2"
    assert return_route(choice("TXG300"), []) is None  # Has both directions itself.
    # Elsewhere both directions share a name.
    there, back = RouteChoice("INT1", "1815", pathid=0, directions=("金山",)), RouteChoice("INT2", "1815", pathid=1, directions=("臺北",))
    assert return_route(there, [back]) is back


def test_values_from_suggestions_are_told_from_typed_text():
    assert is_route_id("TPE157463") and not is_route_id("307") and not is_route_id("307莒光往撫遠街")
    assert parse_path_stop("0:1001") == (0, "1001")
    assert parse_path_stop("西門") is None and parse_path_stop("0:") is None and parse_path_stop(None) is None
    assert parse_stop_value("TPE:臺北車站(忠孝)") == ("TPE", "臺北車站(忠孝)")
    assert parse_stop_value("中山路:口") == (None, "中山路:口")


def test_stops_are_found_by_value_id_or_name():
    route = build_route_view({"routeid": "TXG300", **WORLD.routes["TXG300"]}, None)

    def found(text, **kwargs):
        return [(path.pathid, row.stopid) for path, row in find_stops(route, text, **kwargs)]

    assert found("1:U2") == [(1, "U2")]
    assert found("科博館") == [(0, "T2"), (1, "U2")]
    assert found("科博館", pathid=1) == [(1, "U2")]
    assert found("台中車站") == [(0, "T1"), (1, "U3")]  # 台 and 臺 are the same.
    assert found("靜宜") == [(0, "T3"), (1, "U1")]
    assert found("沒有這站") == [] and found("") == []


def test_kerbs_shared_by_two_cities_are_one_place():
    rows = WORLD.search_stops("西門", None)
    places = stop_places(rows)
    assert {(place.name, place.region) for place in places} >= {("西門", "TPE")}
    assert {row["routeid"] for row in rows_at(rows, "西門", "TPE")} == {"TPE1", "TPE2", "TPE3", "NWT9"}
    far_away = [{**rows[0], "routeid": "KHH1", "city_code": "KHH", "lat": 22.6, "lon": 120.3}]
    assert len(rows_at([*rows, *far_away], "西門", "TPE")) == len(rows)


def test_a_place_in_the_riders_city_is_the_one_meant():
    places = [StopPlace("市政府", "HSZ"), StopPlace("市政府", "TXG"), StopPlace("市政府前", "TPE")]
    assert best_place(places, "市政府") is None
    assert best_place(places, "市政府", ("TXG",)).region == "TXG"
    assert best_place(places, "市政府前").region == "TPE"


def test_direct_routes_run_the_right_way_and_take_the_shortest_ride():
    found = direct_routes(WORLD.search_stops("板橋前站", None), WORLD.search_stops("西門", None))
    assert {(row["routeid"], row["stops_between"]) for row in found} == {("TPE1", 3), ("TPE3", 1)}  # Not TPE2: the way back.
    here = {"routeid": "R", "pathid": 0, "stopid": "a", "stop_name": "A"}
    there = {"routeid": "R", "pathid": 0, "stopid": "b", "stop_name": "B"}
    loop = direct_routes([{**here, "seq": 1}, {**here, "seq": 9}], [{**there, "seq": 5}, {**there, "seq": 10}])
    assert [(row["seq"], row["stops_between"]) for row in loop] == [(9, 1)]


def test_a_loop_calls_at_its_terminal_twice():
    here, there = WORLD.search_stops("科博館", ["TXG"]), WORLD.search_stops("臺中車站", ["TXG"])
    found = direct_routes(here, there)
    assert [row["routeid"] for row in found] == ["TXG300"]
    assert doubtful_routes(here, there, found) == ["TXG307"]  # Not 300, which was found the other way.
    assert doubtful_routes(here, here, []) == []  # Nobody rides to where they are.
    static = {"routeid": "TXG307", **WORLD.routes["TXG307"]}
    for end in ("TXG:臺中車站", "台中 台中車站", "臺中車", "stop 臺中車站"):
        calls = every_call(there, static, end)
        assert [(row["routeid"], row["seq"], row["stop_name"]) for row in calls] == [("TXG307", 1, "臺中車站"), ("TXG307", 4, "臺中車站")]
    assert every_call(there, static, "TXG:臺中車") == []  # A suggestion means that very stop.
    assert [row["stops_between"] for row in direct_routes(here, calls)] == [2]
