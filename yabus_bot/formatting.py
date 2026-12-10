"""Pure presentation helpers (no Discord I/O), shared by the cogs and tests."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .i18n import t

EMBED_COLOR = 0x1E88E5
ARRIVING_SECONDS = 30
SOON_SECONDS = 90


@dataclass
class StopRow:
    seq: int
    stopid: str
    name: str
    eta: int | None = None
    message: str = ""
    arriving: bool = False
    plates: list[str] = field(default_factory=list)
    has_realtime: bool = False


@dataclass
class RoutePath:
    pathid: int
    name: str
    stops: list[StopRow]


@dataclass
class RouteView:
    routeid: str
    name: str
    paths: list[RoutePath]
    stale: bool = False
    updated_at: int | None = None

    def path(self, pathid: int) -> RoutePath | None:
        return next((path for path in self.paths if path.pathid == pathid), None)


def discord_time(epoch: int | float | None, style: str = "R") -> str:
    """Discord renders these in each viewer's own timezone and language."""
    if epoch is None:
        return "-"
    return f"<t:{int(epoch)}:{style}>"


def format_eta(language: str, seconds: int | None, message: str = "", arriving: bool = False) -> str:
    if seconds is not None:
        if arriving or seconds <= ARRIVING_SECONDS:
            return t(language, "eta.arriving")
        if seconds < SOON_SECONDS:
            return t(language, "eta.soon")
        return t(language, "eta.minutes", minutes=seconds // 60)
    message = (message or "").strip()
    return message or t(language, "eta.unknown")


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def bucket_estimate(bucket: dict[str, Any], *, reference_at: int | None, now: float | None = None) -> tuple[int | None, bool]:
    """Soonest ETA (seconds from now) of a realtime stop bucket, and whether a bus is arriving.

    BusAPI already adjusts ETAs to ``eta_reference_at`` (when the snapshot was
    built); a cached snapshot may be a few seconds old, so count down from it.
    """
    now = time.time() if now is None else now
    candidates: list[tuple[int, bool]] = []
    top = _int_or_none(bucket.get("eta"))
    if top is not None:
        candidates.append((top, False))
    for entry in bucket.get("etas") or []:
        if isinstance(entry, dict):
            value = _int_or_none(entry.get("eta"))
            if value is not None:
                candidates.append((value, bool(entry.get("is_arriving"))))
    if not candidates:
        return None, False
    eta, arriving = min(candidates, key=lambda item: item[0])
    reference = _int_or_none(bucket.get("eta_reference_at")) or reference_at
    elapsed = max(0, int(now) - reference) if reference else 0
    return max(0, eta - elapsed), arriving


def build_route_view(static: dict[str, Any], snapshot: dict[str, Any] | None, *, now: float | None = None) -> RouteView:
    realtime: dict[tuple[int, str], dict[str, Any]] = {}
    reference_at = None
    if snapshot:
        reference_at = _int_or_none(snapshot.get("eta_reference_at"))
        for path in snapshot.get("paths") or []:
            pathid = _int_or_none(path.get("pathid"))
            for bucket in path.get("stops") or []:
                if pathid is not None and isinstance(bucket, dict):
                    realtime[(pathid, str(bucket.get("stopid")))] = bucket
    paths: list[RoutePath] = []
    for path in static.get("paths") or []:
        pathid = int(path.get("pathid") or 0)
        rows: list[StopRow] = []
        for stop in path.get("stops") or []:
            stopid = str(stop.get("stopid"))
            bucket = realtime.get((pathid, stopid))
            row = StopRow(seq=int(stop.get("seq") or 0), stopid=stopid, name=str(stop.get("name") or stopid))
            if bucket is not None:
                row.has_realtime = True
                row.eta, row.arriving = bucket_estimate(bucket, reference_at=reference_at, now=now)
                row.message = str(bucket.get("message") or "")
                row.plates = [str(bus.get("id")) for bus in bucket.get("buses") or [] if isinstance(bus, dict) and bus.get("id")]
            rows.append(row)
        rows.sort(key=lambda row: row.seq)
        paths.append(RoutePath(pathid=pathid, name=str(path.get("name") or pathid), stops=rows))
    return RouteView(
        routeid=str(static.get("routeid") or ""),
        name=str(static.get("name") or static.get("routeid") or ""),
        paths=paths,
        stale=bool(snapshot and snapshot.get("stale")),
        updated_at=_int_or_none(snapshot.get("eta_reference_at")) if snapshot else None,
    )


def stop_line(language: str, row: StopRow, *, highlight: bool = False) -> str:
    eta = format_eta(language, row.eta, row.message, row.arriving)
    bus = " 🚌" if row.plates else ""
    name = f"**{row.name}**" if highlight else row.name
    return f"`{eta:>6}` {name}{bus}"


def page_count(total: int, per_page: int) -> int:
    return max(1, (total + per_page - 1) // per_page)


def route_page_lines(language: str, path: RoutePath, *, page: int, per_page: int = 20,
                     highlight_stopid: str | None = None) -> list[str]:
    start = page * per_page
    return [
        stop_line(language, row, highlight=row.stopid == highlight_stopid)
        for row in path.stops[start:start + per_page]
    ]


def page_of_stop(path: RoutePath, stopid: str, per_page: int = 20) -> int:
    for index, row in enumerate(path.stops):
        if row.stopid == stopid:
            return index // per_page
    return 0


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


# --- reminders -------------------------------------------------------------------------

_DAY_SETS = {
    (1, 2, 3, 4, 5, 6, 7): "remind.days.daily",
    (1, 2, 3, 4, 5): "remind.days.weekdays",
    (6, 7): "remind.days.weekends",
}
_DAY_NAMES = {
    "zh-TW": ["一", "二", "三", "四", "五", "六", "日"],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}


def describe_days(language: str, weekdays: list[int]) -> str:
    key = _DAY_SETS.get(tuple(sorted(weekdays)))
    if key:
        return t(language, key)
    names = _DAY_NAMES.get(language, _DAY_NAMES["zh-TW"])
    joined = "、".join(names[day - 1] for day in sorted(weekdays) if 1 <= day <= 7)
    return f"週{joined}" if language == "zh-TW" else joined


def describe_schedule(language: str, schedule: dict[str, Any]) -> str:
    if schedule.get("type") == "once":
        return t(language, "remind.schedule.once_until", until=discord_time(schedule.get("until"), "t"))
    return t(
        language,
        "remind.schedule.weekly",
        days=describe_days(language, list(schedule.get("weekdays") or [])),
        start=schedule.get("start", "?"),
        end=schedule.get("end", "?"),
    )


def describe_channels(language: str, channels: list[str]) -> str:
    return " + ".join(t(language, f"remind.channel.{channel}") for channel in channels if channel)


def reminder_summary(language: str, reminder: dict[str, Any]) -> str:
    return t(
        language,
        "remind.summary",
        route=reminder.get("route_name") or reminder.get("routeid"),
        direction=reminder.get("path_name") or reminder.get("pathid"),
        stop=reminder.get("stop_name") or reminder.get("stopid"),
        minutes=reminder.get("threshold_minutes"),
        schedule=describe_schedule(language, reminder.get("schedule") or {}),
        channels=describe_channels(language, list(reminder.get("channels") or [])),
    )


def reminder_status_line(language: str, reminder: dict[str, Any]) -> str:
    parts = []
    status = reminder.get("last_status")
    if status:
        parts.append(t(language, f"remind.status.{status}"))
    if not reminder.get("enabled", True):
        parts.append(t(language, "remind.paused"))
    error = reminder.get("last_delivery_error")
    if error:
        parts.append(t(language, "remind.delivery_error", error=truncate(str(error), 80)))
    return "・".join(parts)


# --- trips -----------------------------------------------------------------------------


def trip_status_text(language: str, request: dict[str, Any]) -> str:
    status = str(request.get("status") or "pending")
    text = t(language, f"track.status.{status}")
    reason = request.get("status_reason")
    if reason and status in {"failed", "declined"}:
        text = f"{text}（{t(language, f'track.reason.{reason}')}）" if language == "zh-TW" else f"{text} ({t(language, f'track.reason.{reason}')})"
    push = str(request.get("push_status") or "")
    if status == "pending" and push and push != "sent":
        text = f"{text} {t(language, f'track.push.{push}')}"
    return text


# --- YouBike ---------------------------------------------------------------------------


def bike_matches(stations: list[dict[str, Any]], query: str, *, limit: int = 10) -> list[dict[str, Any]]:
    needle = query.strip().lower()
    if not needle:
        return []
    def score(station: dict[str, Any]) -> tuple[int, str]:
        name = str(station.get("name") or "").lower()
        address = str(station.get("address") or "").lower()
        if needle in name:
            return (0 if name.endswith(needle) or name.startswith(needle) else 1, name)
        if needle in address:
            return (2, name)
        return (9, name)
    matched = [station for station in stations if score(station)[0] < 9]
    matched.sort(key=score)
    return matched[:limit]


def bike_station_name(station: dict[str, Any]) -> str:
    name = str(station.get("name") or station.get("station_id") or "?")
    # TDX names look like "YouBike2.0_捷運市政府站(3號出口)"; drop the prefix.
    return name.split("_", 1)[1] if name.startswith("YouBike") and "_" in name else name
