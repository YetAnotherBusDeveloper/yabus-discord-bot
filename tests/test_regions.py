import pytest

from yabus_bot import regions


@pytest.mark.parametrize(("typed", "codes", "rest"), [
    ("台中 300", ("TXG",), "300"),
    ("臺中市 300", ("TXG",), "300"),
    ("300 台中", ("TXG",), "300"),
    ("300 taichung", ("TXG",), "300"),
    ("New Taipei 9", ("NWT",), "9"),
    ("嘉義 公園", ("CYI", "CYQ"), "公園"),
    ("３０７", (), "307"),
    ("台中", (), "台中"),  # On its own it may be part of a name.
    ("台中車站", (), "台中車站"),
    ("台北車站 市府", (), "台北車站 市府"),
])
def test_a_city_can_be_typed_with_the_query(typed, codes, rest):
    assert regions.split_region(typed) == (codes, rest)


def test_names_can_be_repeated_the_way_they_were_typed():
    assert regions.without_city("台中市 臺中車站") == "臺中車站"
    assert regions.without_city("臺中車站 台中 ") == "臺中車站"
    assert regions.without_city(" MRT Ximen") == "MRT Ximen"
    assert regions.without_city("New Taipei Banqiao") == "banqiao"  # Two words of city: this is as good as it gets.


def test_a_route_number_may_follow_the_city_directly():
    assert regions.split_region("台中300", route=True) == (("TXG",), "300")
    assert regions.split_region("新北藍1", route=True) == (("NWT",), "藍1")
    assert regions.split_region("台中300") == ((), "台中300")
    # Names of routes and stops that merely start with a city stay whole.
    assert regions.split_region("台中車站", route=True) == ((), "台中車站")


def test_neighbours_share_stops_but_islands_do_not():
    assert regions.with_neighbours("TPE") == ("TPE", "NWT", "KEE", "INT")
    assert regions.with_neighbours("KIN") == ("KIN",)
    for region in regions.REGIONS.values():
        assert all(code in regions.REGIONS for code in region.near), region.code


def test_the_riders_own_cities_rank_first():
    codes = ["KHH", "TPE", "PIF", "TXG"]
    assert sorted(codes, key=regions.rank)[:2] == ["TPE", "TXG"]
    assert sorted(codes, key=lambda code: regions.rank(code, ("PIF",)))[0] == "PIF"


def test_west_taipei_is_searched_in_both_bike_systems():
    # Closer to New Taipei's centre than to its own.
    assert set(regions.bike_cities_near(25.0421, 121.5083)) == {"Taipei", "NewTaipei"}
    assert regions.bike_cities_near(23.5655, 119.5865) == []  # Penghu


def test_app_providers_map_to_authorities():
    assert [regions.provider_region(name) for name in ("tpe", "inter", "tcc", "twn")] == ["TPE", "INT", "TXG", "NWT"]
