"""Bus authorities: the three-letter prefix of every route ID, and how people write them.

BusAPI identifies an authority by prefix (``TPE307`` is a Taipei route). Riders
think in cities, so lists show the city's name and a query may carry one
("台中 300", "300 taichung", "台中300").
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

from .i18n import EN

INTERCITY = "INT"


@dataclass(frozen=True)
class Region:
    code: str
    zh: str
    en: str
    lat: float
    lon: float
    # Authorities whose buses commonly share stops with this one.
    near: tuple[str, ...] = ()
    # BusAPI's key for the city's YouBike system, if it has one.
    bike_city: str | None = None

    def name(self, language: str) -> str:
        return self.en if language == EN else self.zh


# Names, order and centres follow the app's ``BusProvider``.
REGIONS: dict[str, Region] = {
    region.code: region
    for region in (
        Region("KEE", "基隆市", "Keelung", 25.1283, 121.7419, ("NWT", "TPE")),
        Region("TPE", "台北市", "Taipei", 25.0330, 121.5654, ("NWT", "KEE"), "Taipei"),
        Region("NWT", "新北市", "New Taipei", 25.0119, 121.4638, ("TPE", "KEE", "TAO", "ILA"), "NewTaipei"),
        Region(INTERCITY, "公路客運", "Intercity", 23.6978, 120.9605),
        Region("TAO", "桃園市", "Taoyuan", 24.9937, 121.3010, ("NWT", "HSQ"), "Taoyuan"),
        Region("HSZ", "新竹市", "Hsinchu City", 24.8042, 120.9717, ("HSQ",), "Hsinchu"),
        Region("HSQ", "新竹縣", "Hsinchu County", 24.8396, 121.0047, ("HSZ", "TAO", "MIA"), "HsinchuCounty"),
        Region("MIA", "苗栗縣", "Miaoli", 24.5602, 120.8214, ("HSQ", "TXG")),
        Region("TXG", "台中市", "Taichung", 24.1477, 120.6736, ("CHA", "MIA", "NAN"), "Taichung"),
        Region("CHA", "彰化縣", "Changhua", 24.0817, 120.5380, ("TXG", "NAN", "YUN")),
        Region("NAN", "南投縣", "Nantou", 23.9157, 120.6639, ("TXG", "CHA", "YUN")),
        Region("YUN", "雲林縣", "Yunlin", 23.7092, 120.4313, ("CHA", "NAN", "CYQ")),
        Region("CYI", "嘉義市", "Chiayi City", 23.4801, 120.4491, ("CYQ",), "Chiayi"),
        Region("CYQ", "嘉義縣", "Chiayi County", 23.4586, 120.3326, ("CYI", "YUN", "TNN")),
        Region("TNN", "台南市", "Tainan", 22.9999, 120.2269, ("CYQ", "KHH"), "Tainan"),
        Region("KHH", "高雄市", "Kaohsiung", 22.6273, 120.3014, ("TNN", "PIF"), "Kaohsiung"),
        Region("PIF", "屏東縣", "Pingtung", 22.5519, 120.5487, ("KHH", "TTT"), "PingtungCounty"),
        Region("ILA", "宜蘭縣", "Yilan", 24.7570, 121.7532, ("NWT", "HUA")),
        Region("HUA", "花蓮縣", "Hualien", 23.9872, 121.6015, ("ILA", "TTT")),
        Region("TTT", "台東縣", "Taitung", 22.7583, 121.1444, ("HUA", "PIF")),
        Region("PEN", "澎湖縣", "Penghu", 23.5655, 119.5865),
        Region("KIN", "金門縣", "Kinmen", 24.4326, 118.3171),
        Region("LIE", "連江縣", "Lienchiang (Matsu)", 26.1600, 119.9510),
    )
}

_ISLANDS = frozenset({"PEN", "KIN", "LIE"})

# Breaks ties between equally good matches when nothing is known about the rider.
_BY_RIDERSHIP = ("TPE", "NWT", "TAO", "TXG", "TNN", "KHH", INTERCITY)

# Beyond the names above. Several codes: the word alone does not say which one.
_EXTRA_ALIASES: dict[str, tuple[str, ...]] = {
    "北市": ("TPE",),
    "新竹": ("HSZ", "HSQ"),
    "嘉義": ("CYI", "CYQ"),
    "hsinchu": ("HSZ", "HSQ"),
    "chiayi": ("CYI", "CYQ"),
    "客運": (INTERCITY,),
    "國道": (INTERCITY,),
    "馬祖": ("LIE",),
    "matsu": ("LIE",),
}


def normalize(text: str) -> str:
    """Fold what riders type: full-width digits, letter case, 臺/台, extra spaces."""
    folded = unicodedata.normalize("NFKC", text).casefold().replace("臺", "台")
    return " ".join(folded.split())


def _build_aliases() -> dict[str, tuple[str, ...]]:
    aliases = dict(_EXTRA_ALIASES)
    for region in REGIONS.values():
        for alias in (region.zh, region.zh.rstrip("市縣"), region.en, region.code):
            aliases.setdefault(normalize(alias), (region.code,))
    return aliases


_ALIASES = _build_aliases()
_LONGEST_FIRST = sorted(_ALIASES, key=len, reverse=True)
# "台中300", "新北藍1": a route number may follow the city directly. Anything
# else that starts with a city name is more likely a stop ("台中車站").
_ROUTE_START = re.compile(r"[0-9a-z紅藍綠棕橘黃]")


def region_code(routeid: str) -> str:
    return routeid[:3].upper()


def region_name(code: str, language: str) -> str:
    region = REGIONS.get(code)
    return region.name(language) if region else code


def provider_region(provider: str) -> str:
    """The app's ``BusProvider.name`` (cloud favorites) as an authority code."""
    lowered = provider.strip().lower()
    return {"inter": INTERCITY, "tcc": "TXG", "twn": "NWT"}.get(lowered, lowered.upper())


def with_neighbours(code: str) -> tuple[str, ...]:
    """Authorities whose routes may serve the same stops as ``code``'s."""
    region = REGIONS.get(code)
    if region is None:
        return (code,)
    if code in _ISLANDS or code == INTERCITY:
        return (code,)
    return (code, *region.near, INTERCITY)


def split_region(query: str, *, route: bool = False) -> tuple[tuple[str, ...], str]:
    """Take a city out of a query: ``"台中 300"`` -> ``(("TXG",), "300")``.

    A city on its own is left in the query: it may well be part of a stop name
    or a destination. ``route`` also accepts a number right after the city.
    """
    text = normalize(query)
    for alias in _LONGEST_FIRST:
        if text.startswith(f"{alias} "):
            return _ALIASES[alias], text[len(alias) + 1:]
        if text.endswith(f" {alias}"):
            return _ALIASES[alias], text[: -len(alias) - 1]
        if route and not alias.isascii() and text.startswith(alias) and _ROUTE_START.match(text[len(alias):]):
            return _ALIASES[alias], text[len(alias):]
    return (), text


def without_city(query: str) -> str:
    """A query without its city, spelled the way it was typed if that is easy to tell apart."""
    text = query.strip()
    codes, rest = split_region(text)
    if not codes:
        return text
    return next((part for part in (text.partition(" ")[2], text.rpartition(" ")[0]) if normalize(part) == rest), rest)


def rank(code: str, preferred: tuple[str, ...] | list[str] = ()) -> int:
    """Sort key: the rider's own cities first (most recent first), then by size."""
    if code in preferred:
        return list(preferred).index(code)
    base = len(preferred)
    return base + (_BY_RIDERSHIP.index(code) if code in _BY_RIDERSHIP else len(_BY_RIDERSHIP))


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Flat-earth metres: plenty for "is this the same stop"."""
    dy = (lat2 - lat1) * 111_320
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, dy)


def bike_cities_near(lat: float, lon: float, *, limit: int = 2, within_km: float = 45) -> list[str]:
    """YouBike systems that may have a station here, nearest city centre first.

    More than one because centres mislead near a border: west Taipei is closer
    to New Taipei's centre than to its own.
    """
    distances = sorted(
        (distance_m(lat, lon, region.lat, region.lon), region.bike_city)
        for region in REGIONS.values()
        if region.bike_city
    )
    return [city for distance, city in distances[:limit] if distance <= within_km * 1000]
