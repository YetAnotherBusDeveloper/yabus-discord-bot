"""App link identifiers must match the YABus app bit for bit.

The vectors are the output of the app's own Dart functions run on the Dart VM
(copies of BusRepository._routeKeyForRouteId / _parseStopId from
yetanotherbusapp lib/core/bus_repository.dart, `dart run`, 2026-12-10).
BusAPI's test_integrations_api.py asserts the same vectors.
"""

from urllib.parse import parse_qs, urlsplit

import pytest

from yabus_bot import applinks

ROUTE_KEY_VECTORS = [
    ("TPE307", 355841368),
    ("NWT10417", 953950041),
    ("INT9001", 2030543924),
    ("TXG300", 902455435),
    ("KHH紅1", 224707172),
    ("TPE\U0001F600", 854885921),
]
STOP_ID_VECTORS = [
    ("1001", 1001), (" 42 ", 42), ("+7", 7), ("-3", -3), ("0x1F", 31),
    ("TPE12345", 1860763547), ("站牌A", 31636061),
    ("99999999999999999999", 558558417), ("1_000", 534825905), ("", 17),
]


@pytest.mark.parametrize(("routeid", "expected"), ROUTE_KEY_VECTORS)
def test_route_key_matches_dart(routeid, expected):
    assert applinks.route_key(routeid) == expected


@pytest.mark.parametrize(("raw", "expected"), STOP_ID_VECTORS)
def test_stop_id_matches_dart(raw, expected):
    assert applinks.stop_id(raw) == expected


def test_provider_names_follow_bus_provider_enum():
    assert applinks.provider("TPE307") == "tpe"
    assert applinks.provider("INT9001") == "inter"
    assert applinks.provider("KHH紅1") == "khh"


def test_route_url_matches_app_route_detail_path():
    url = applinks.route_url("https://busapp.avianjay.sbs/", "TPE307", pathid=1, stopid="1001", dest_stopid="TPE12345")
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "busapp.avianjay.sbs", "/route/tpe/355841368")
    assert parse_qs(parts.query) == {
        "routeId": ["TPE307"],
        "pathId": ["1"],
        "stopId": ["1001"],
        "destinationPathId": ["1"],
        "destinationStopId": ["1860763547"],
    }


def test_absolute_keeps_full_urls_and_joins_paths():
    assert applinks.absolute("https://a.example/", "/route/x") == "https://a.example/route/x"
    assert applinks.absolute("https://a.example", "https://b.example/x") == "https://b.example/x"
    assert applinks.absolute("https://a.example", None) is None
