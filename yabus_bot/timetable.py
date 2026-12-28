"""Which scheduled departures run on a given day. Pure functions, no I/O.

Same rule as the app (``route_detail_screen.dart``): an entry runs on the
weekdays it lists, and on holidays if it is flagged for them. The holiday
calendar decides what a holiday is; without an entry there, weekends are.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Headway:
    """Buses every so many minutes for part of the day."""

    start: str
    end: str
    shortest: int | None
    longest: int | None

    @property
    def minutes(self) -> str:
        bounds = [str(value) for value in dict.fromkeys((self.shortest, self.longest)) if value]
        return "–".join(bounds) or "?"


@dataclass
class DaySchedule:
    departures: list[str] = field(default_factory=list)  # "HH:MM" from the first stop, in order
    headways: list[Headway] = field(default_factory=list)
    # Some authorities (Kinmen) publish times without saying on which days.
    undated: bool = False

    def __bool__(self) -> bool:
        return bool(self.departures or self.headways)

    def by_hour(self) -> dict[str, list[str]]:
        hours: dict[str, list[str]] = {}
        for time in self.departures:
            hours.setdefault(time[:2], []).append(time[3:])
        return hours

    def next_after(self, clock: str) -> str | None:
        return next((time for time in self.departures if time >= clock), None)


def is_holiday(day: date, calendar: Mapping[date, bool]) -> bool:
    return calendar.get(day, day.weekday() >= 5)


def runs_on(entry: Mapping[str, Any], day: date, calendar: Mapping[date, bool]) -> bool:
    days = entry.get("service_days") or {}
    if not any(days.values()):
        return True
    return bool(days.get(WEEKDAYS[day.weekday()]) or (days.get("holiday") and is_holiday(day, calendar)))


def _clock(value: Any) -> str:
    """``"5:07"`` or ``"05:07:00"`` as ``"05:07"``."""
    hours, separator, rest = str(value or "").strip().partition(":")
    return f"{hours:0>2}:{rest[:2]}" if separator and hours.isdecimal() else ""


def day_schedule(entries: Iterable[Mapping[str, Any]], direction: int, day: date,
                 calendar: Mapping[date, bool]) -> DaySchedule:
    running = [entry for entry in entries if int(entry.get("direction") or 0) == direction and runs_on(entry, day, calendar)]
    departures: set[str] = set()
    headways: dict[Headway, None] = {}  # Variants of a route often repeat each other's.
    for entry in running:
        payload = entry.get("payload") or {}
        if entry.get("kind") == "frequency":
            headways[Headway(_clock(payload.get("start")), _clock(payload.get("end")),
                             payload.get("min_headway"), payload.get("max_headway"))] = None
            continue
        stops = payload.get("stop_times") or []
        departures.add(_clock(stops[0].get("departure") or stops[0].get("arrival")) if stops else "")
    return DaySchedule(
        departures=sorted(departures - {""}),
        headways=sorted(headways, key=lambda headway: headway.start),
        undated=bool(running) and all(not any((entry.get("service_days") or {}).values()) for entry in running),
    )
