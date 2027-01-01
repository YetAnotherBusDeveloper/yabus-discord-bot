"""Pure presentation helpers (no Discord I/O), shared by the cogs and tests."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import regions
from .i18n import EN, STRINGS, t

TAIPEI = timezone(timedelta(hours=8))
EMBED_COLOR = 0x1E88E5
ARRIVING_SECONDS = 30
SOON_SECONDS = 90


@dataclass(frozen=True)
class Arrival:
    """One vehicle's estimate for a stop."""

    seconds: int
    plate: str = ""
    arriving: bool = False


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
    name_en: str = ""
    lat: float | None = None
    lon: float | None = None
    arrivals: list[Arrival] = field(default_factory=list)

    def title(self, language: str) -> str:
        return local_name(language, self.name, self.name_en)


@dataclass
class RoutePath:
    pathid: int
    name: str
    stops: list[StopRow]
    name_en: str = ""


@dataclass
class RouteView:
    routeid: str
    name: str
    paths: list[RoutePath]
    stale: bool = False
    updated_at: int | None = None
    name_en: str = ""
    # When the stops' ETAs were counted down to.
    built_at: float = field(default_factory=time.time)

    @property
    def region(self) -> str:
        return regions.region_code(self.routeid)

    def path(self, pathid: int) -> RoutePath | None:
        return next((path for path in self.paths if path.pathid == pathid), None)

    def direction(self, language: str, path: RoutePath) -> str:
        """``往 撫遠街`` / ``to Fuyuan St.``"""
        if language == EN and is_destination(path.name_en, self.name_en):
            return direction_label(language, path.name_en)
        return direction_label(language, path.name, pathid=path.pathid, route_name=self.name)

    def heading(self, language: str, path: RoutePath) -> str:
        """``307 往 撫遠街``"""
        return towards(language, bilingual(language, self.name, self.name_en), self.direction(language, path), path.name)


# --- names -----------------------------------------------------------------------------

# What the static sync stores when TDX gave a direction no name.
_PLACEHOLDER_NAMES = {"unknown", "path 0", "path 1"}
# "彰化→朝馬" describes the whole trip; "往 彰化→朝馬" would read wrong.
_WHOLE_TRIP = re.compile(r"[→↔－—–-]")


def local_name(language: str, zh: str, en: str | None) -> str:
    return (en or zh) if language == EN else (zh or en or "")


def bilingual(language: str, zh: str, en: str | None) -> str:
    """English readers also get the Chinese name: that is what the signs say."""
    if language == EN and en and en != zh:
        return f"{en} / {zh}"
    return zh or en or ""


def is_destination(name: str | None, route_name: str | None = "") -> bool:
    """Whether a direction's name says where it goes (the app's ``isMeaningfulPathName``)."""
    text = (name or "").strip().casefold()
    return bool(text) and text not in _PLACEHOLDER_NAMES and text != (route_name or "").strip().casefold()


def direction_label(language: str, name: str | None, *, pathid: int | None = None, route_name: str | None = "") -> str:
    if not is_destination(name, route_name):
        if pathid is None:
            return ""
        key = {0: "direction.outbound", 1: "direction.return"}.get(pathid, "direction.other")
        return t(language, key, number=pathid)
    text = str(name).strip()
    if text.startswith("往") or (language != EN and _WHOLE_TRIP.search(text)):
        return text
    return t(language, "direction.to", name=text)


def towards(language: str, route: str, direction: str, destination: str | None) -> str:
    """A route with its direction, unless its name already says so ("307莒光往撫遠街")."""
    if not direction or (language != EN and destination and destination in route):
        return route
    return f"{route} {direction}"


def pad(text: str, width: int) -> str:
    """Right-align inside a code span, where CJK characters take two cells."""
    cells = sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)
    return " " * max(0, width - cells) + text


# --- arrival times ---------------------------------------------------------------------

# BusAPI reports a stop's status in Chinese (its ``STOP_STATUS_MESSAGES``).
_STATUS_KEYS = {
    "尚未發車": "eta.not_departed",
    "交管不停靠": "eta.not_stopping",
    "末班駛離": "eta.last_gone",
    "末班已過": "eta.last_gone",
    "今日未營運": "eta.no_service",
}


def discord_time(epoch: int | float | None, style: str = "R") -> str:
    """Discord renders these in each viewer's own timezone and language."""
    if epoch is None:
        return "-"
    return f"<t:{int(epoch)}:{style}>"


def taipei_clock(epoch: int | float) -> str:
    """``HH:MM`` in Taiwan, for places where Discord does not render timestamps."""
    return datetime.fromtimestamp(epoch, TAIPEI).strftime("%H:%M")


def format_eta(language: str, seconds: int | None, message: str = "", arriving: bool = False) -> str:
    if seconds is not None:
        if arriving or seconds <= ARRIVING_SECONDS:
            return t(language, "eta.arriving")
        if seconds < SOON_SECONDS:
            return t(language, "eta.soon")
        return t(language, "eta.minutes", minutes=seconds // 60)
    message = (message or "").strip()
    if message in _STATUS_KEYS:
        return t(language, _STATUS_KEYS[message])
    # Anything else is the next scheduled time ("12:16") or text we do not know.
    return message or t(language, "eta.unknown")


def wait_key(seconds: int | None, message: str, *, now: float | None = None) -> tuple[int, int]:
    """Sorts stops by their next bus: estimated, then scheduled, then unknown, and those without any more last."""
    if seconds is not None:
        return 0, seconds
    message = message.strip()
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})", message)
    if clock:
        at = datetime.fromtimestamp(time.time() if now is None else now, TAIPEI)
        minutes = int(clock[1]) * 60 + int(clock[2]) - at.hour * 60 - at.minute
        return 1, (minutes + 60) % 1440 - 60  # Up to an hour late, or else tomorrow.
    return {"eta.not_departed": 2, None: 3}.get(_STATUS_KEYS.get(message), 4), 0


def eta_badge(language: str, seconds: int | None, message: str = "", arriving: bool = False) -> str:
    return f"`{pad(format_eta(language, seconds, message, arriving), 8)}`"


def arrival_clock(language: str, seconds: int, *, now: float | None = None) -> str:
    """When a vehicle is due. Discord counts it down, so it stays right without a refresh."""
    at = (time.time() if now is None else now) + seconds
    clock, countdown = discord_time(at, "t"), discord_time(at, "R")
    return f"{clock} ({countdown})" if language == EN else f"{clock}（{countdown}）"


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _elapsed(bucket: dict[str, Any], reference_at: int | None, now: float | None) -> int:
    """Seconds since a bucket's ETAs were right.

    BusAPI already adjusts ETAs to ``eta_reference_at`` (when the snapshot was
    built); a cached snapshot may be a few seconds old, so count down from it.
    """
    reference = _int_or_none(bucket.get("eta_reference_at")) or reference_at
    return max(0, int(time.time() if now is None else now) - reference) if reference else 0


def bucket_estimate(bucket: dict[str, Any], *, reference_at: int | None, now: float | None = None) -> tuple[int | None, bool]:
    """Soonest ETA (seconds from now) of a realtime stop bucket, and whether a bus is arriving."""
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
    return max(0, eta - _elapsed(bucket, reference_at, now)), arriving


def bucket_arrivals(bucket: dict[str, Any], *, reference_at: int | None, now: float | None = None) -> list[Arrival]:
    """Every vehicle with an estimate for this stop, soonest first."""
    elapsed = _elapsed(bucket, reference_at, now)
    arrivals = []
    for entry in bucket.get("etas") or []:
        seconds = _int_or_none(entry.get("eta")) if isinstance(entry, dict) else None
        if seconds is not None:
            arrivals.append(Arrival(max(0, seconds - elapsed), str(entry.get("plate") or ""), bool(entry.get("is_arriving"))))
    return sorted(arrivals, key=lambda arrival: arrival.seconds)


def build_route_view(static: dict[str, Any], snapshot: dict[str, Any] | None, *, now: float | None = None) -> RouteView:
    now = time.time() if now is None else now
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
            row = StopRow(
                seq=int(stop.get("seq") or 0), stopid=stopid, name=str(stop.get("name") or stopid),
                name_en=str(stop.get("name_en") or ""), lat=stop.get("lat"), lon=stop.get("lon"),
            )
            if bucket is not None:
                row.has_realtime = True
                row.eta, row.arriving = bucket_estimate(bucket, reference_at=reference_at, now=now)
                row.message = str(bucket.get("message") or "")
                row.plates = [str(bus.get("id")) for bus in bucket.get("buses") or [] if isinstance(bus, dict) and bus.get("id")]
                row.arrivals = bucket_arrivals(bucket, reference_at=reference_at, now=now)
            rows.append(row)
        rows.sort(key=lambda row: row.seq)
        paths.append(RoutePath(pathid=pathid, name=str(path.get("name") or ""), stops=rows,
                               name_en=str(path.get("name_en") or "")))
    return RouteView(
        routeid=str(static.get("routeid") or ""),
        name=str(static.get("name") or static.get("routeid") or ""),
        paths=paths,
        stale=bool(snapshot and snapshot.get("stale")),
        updated_at=_int_or_none(snapshot.get("eta_reference_at")) if snapshot else None,
        name_en=str(static.get("name_en") or ""),
        built_at=now,
    )


def stop_line(language: str, row: StopRow, *, highlight: bool = False) -> str:
    name = row.title(language)
    bus = " 🚌" if row.plates else ""
    return f"{eta_badge(language, row.eta, row.message, row.arriving)} {f'**{name}**' if highlight else name}{bus}"


def ride_seconds(board: StopRow, dest: StopRow) -> int | None:
    """Travel time between two stops, when one vehicle has an estimate for both."""
    due = {arrival.plate: arrival.seconds for arrival in dest.arrivals if arrival.plate}
    rides = [due[arrival.plate] - arrival.seconds for arrival in board.arrivals if arrival.plate in due]
    return min((ride for ride in rides if ride > 0), default=None)


def page_count(total: int, per_page: int) -> int:
    return max(1, (total + per_page - 1) // per_page)


def page_of_stop(path: RoutePath, stopid: str | None, per_page: int = 20) -> int:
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


def day_label(language: str, day: date, *, holiday: bool = False) -> str:
    """``12/28（一）``, with a mark on holidays."""
    name = _DAY_NAMES.get(language, _DAY_NAMES["zh-TW"])[day.weekday()]
    label = f"{day.month}/{day.day}（{name}）" if language == "zh-TW" else f"{name} {day.month}/{day.day}"
    # A weekend is off anyway; what needs saying is a holiday or a working day out of the ordinary.
    if holiday == (day.weekday() >= 5):
        return label
    return f"{label} ・ {t(language, 'schedule.holiday' if holiday else 'schedule.workday')}"


def taipei_day_clock(epoch: int | float) -> str:
    """``M/D HH:MM`` in Taiwan, for a time that may be on another day."""
    moment = datetime.fromtimestamp(epoch, TAIPEI)
    return f"{moment.month}/{moment.day} {moment:%H:%M}"


def describe_schedule(language: str, schedule: dict[str, Any], *, plain: bool = False) -> str:
    if schedule.get("type") == "once":
        until, start = schedule.get("until"), schedule.get("from")
        shown = taipei_clock(until) if plain and until is not None else discord_time(until, "t")
        if start is not None:
            # A window set up ahead (through the app or an AI assistant), e.g. tomorrow 07:30–08:30.
            begins = taipei_day_clock(start) if plain else discord_time(start, "f")
            return t(language, "remind.schedule.once_window", start=begins, until=shown)
        return t(language, "remind.schedule.once_until", until=shown)
    return t(
        language,
        "remind.schedule.weekly",
        days=describe_days(language, list(schedule.get("weekdays") or [])),
        start=schedule.get("start", "?"),
        end=schedule.get("end", "?"),
    )


def describe_channels(language: str, channels: list[str]) -> str:
    return " + ".join(t(language, f"remind.channel.{channel}") for channel in channels if channel)


def named_route(language: str, record: dict[str, Any]) -> str:
    """The route and direction of a reminder or trip, as BusAPI describes them."""
    route, destination = str(record.get("route_name") or record.get("routeid") or "?"), record.get("path_name")
    direction = direction_label(language, destination, pathid=_int_or_none(record.get("pathid")), route_name=route)
    return towards(language, route, direction, destination)


def reminder_summary(language: str, reminder: dict[str, Any], *, plain: bool = False) -> str:
    """``plain``: for autocomplete and menu labels, where Discord shows ``<t:...>`` as is."""
    return t(
        language,
        "remind.summary",
        route=named_route(language, reminder),
        stop=reminder.get("stop_name") or reminder.get("stopid"),
        minutes=reminder.get("threshold_minutes"),
        schedule=describe_schedule(language, reminder.get("schedule") or {}, plain=plain),
        channels=describe_channels(language, list(reminder.get("channels") or [])),
    )


def reminder_status_line(language: str, reminder: dict[str, Any]) -> str:
    parts = []
    if reminder.get("source") == "mcp":
        # Never the client's own name: whoever registered the AI client chose it.
        parts.append(t(language, "remind.source.mcp"))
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
        key = f"track.reason.{reason}"
        explained = t(language, key) if key in STRINGS else t(language, "track.reason.other")
        text = f"{text}（{explained}）" if language == "zh-TW" else f"{text} ({explained})"
    push = str(request.get("push_status") or "")
    if status == "pending" and push and push != "sent":
        key = f"track.push.{push}"
        # A push state added to BusAPI later must not show up as a raw key.
        if key in STRINGS:
            text = f"{text} {t(language, key)}"
    return text


# --- YouBike ---------------------------------------------------------------------------


def bike_matches(stations: list[dict[str, Any]], query: str, *, limit: int = 10) -> list[dict[str, Any]]:
    needle = regions.normalize(query)
    if not needle:
        return []

    def score(station: dict[str, Any]) -> tuple[int, str]:
        name = regions.normalize(f"{station.get('name') or ''} {station.get('name_en') or ''}")
        address = regions.normalize(str(station.get("address") or ""))
        if needle == regions.normalize(bike_station_name(station)):
            return (-1, name)
        if needle in name:
            return (0 if name.endswith(needle) or name.startswith(needle) else 1, name)
        if needle in address:
            return (2, name)
        return (9, name)
    matched = [station for station in stations if score(station)[0] < 9]
    matched.sort(key=score)
    return matched[:limit]


def bike_station_name(station: dict[str, Any], language: str = "zh-TW") -> str:
    name = local_name(language, str(station.get("name") or station.get("station_id") or "?"), station.get("name_en"))
    # TDX names look like "YouBike2.0_捷運市政府站(3號出口)"; drop the prefix.
    return name.split("_", 1)[1] if name.startswith("YouBike") and "_" in name else name
