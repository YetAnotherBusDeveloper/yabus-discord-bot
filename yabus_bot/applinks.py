"""Links that open a route in the YABus app (or the WebApp in a browser).

``https://busapp.avianjay.sbs/route/{provider}/{routeKey}?...`` is an Android
App Link and an iOS Universal Link, so the same URL opens the installed app or
falls back to the WebApp. The app identifies routes by a 31-bit FNV-1a hash of
the route ID and stops by an integer ID; these helpers reproduce the app's
algorithm (``lib/core/bus_repository.dart``) and are kept in sync with BusAPI's
``app/integrations/transit.py`` by shared test vectors.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

_FNV_OFFSET = 0x811C9DC5
_FNV_PRIME = 0x01000193
_MASK31 = 0x7FFFFFFF


def _utf16_code_units(value: str) -> list[int]:
    encoded = value.encode("utf-16-le")
    return [int.from_bytes(encoded[index:index + 2], "little") for index in range(0, len(encoded), 2)]


def route_key(routeid: str) -> int:
    value = _FNV_OFFSET
    for unit in _utf16_code_units(routeid):
        value ^= unit
        value = (value * _FNV_PRIME) & _MASK31
    return value


_DART_INT = re.compile(r"[+-]?(?:0[xX][0-9a-fA-F]+|[0-9]+)")
_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1


def _dart_int_try_parse(text: str) -> int | None:
    """``int.tryParse`` on the Dart VM: decimal or 0x-hex, 64-bit, else None."""
    if not _DART_INT.fullmatch(text):
        return None
    negative = text.startswith("-")
    body = text.lstrip("+-")
    value = int(body[2:], 16) if body[:2].lower() == "0x" else int(body)
    value = -value if negative else value
    return value if _INT64_MIN <= value <= _INT64_MAX else None


def stop_id(raw: str | int) -> int:
    """``BusRepository._parseStopId``: numeric IDs as-is, anything else hashed."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    text = str(raw).strip()
    parsed = _dart_int_try_parse(text)
    if parsed is not None:
        return parsed
    value = 17
    for unit in _utf16_code_units(text):
        value = (value * 31 + unit) & _MASK31
    return value


def provider(routeid: str) -> str:
    """``BusProvider.name`` in the app: the 3-letter authority prefix, INT -> inter."""
    prefix = routeid[:3].lower()
    return "inter" if prefix == "int" else prefix


def route_path(
    routeid: str,
    *,
    pathid: int | None = None,
    stopid: str | int | None = None,
    dest_stopid: str | int | None = None,
) -> str:
    params: dict[str, str] = {"routeId": routeid}
    if pathid is not None:
        params["pathId"] = str(int(pathid))
    if stopid is not None:
        params["stopId"] = str(stop_id(stopid))
    if dest_stopid is not None and pathid is not None:
        params["destinationPathId"] = str(int(pathid))
        params["destinationStopId"] = str(stop_id(dest_stopid))
    return f"/route/{provider(routeid)}/{route_key(routeid)}?{urlencode(params)}"


def absolute(base: str, path: str | None) -> str | None:
    if not path:
        return None
    if path.startswith(("https://", "http://")):
        return path
    return f"{base.rstrip('/')}/{path.lstrip('/')}"


def route_url(base: str, routeid: str, **kwargs: object) -> str:
    return f"{base.rstrip('/')}{route_path(routeid, **kwargs)}"  # type: ignore[arg-type]
