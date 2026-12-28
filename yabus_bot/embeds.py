"""Embed builders. Pure functions of data, so they are unit-testable offline."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import discord

from . import applinks, regions
from .formatting import (
    EMBED_COLOR,
    RoutePath,
    RouteView,
    StopRow,
    arrival_clock,
    bike_station_name,
    discord_time,
    eta_badge,
    format_eta,
    local_name,
    named_route,
    reminder_status_line,
    reminder_summary,
    ride_seconds,
    stop_line,
    trip_status_text,
    truncate,
)
from .i18n import t
from .services import StopBoardData, StopCall, favorite_estimate
from .timetable import DaySchedule

BIKE_COLOR = 0xF9A825
STATUS_COLORS = {
    "started": 0x43A047,
    "declined": 0xE53935,
    "failed": 0xE53935,
    "expired": 0x757575,
    "cancelled": 0x757575,
    "superseded": 0x757575,
}
BLANK = "\u200b"


def _footer(embed: discord.Embed, parts: Sequence[str], *, updated_at: float | None = None) -> None:
    text = " ・ ".join(part for part in parts if part)
    if text:
        embed.set_footer(text=truncate(text, 2048))
    if updated_at:
        embed.timestamp = datetime.fromtimestamp(updated_at, tz=timezone.utc)


def _realtime_notes(language: str, route: RouteView) -> list[str]:
    return [t(language, "bus.stale")] if route.stale else []


# --- routes ----------------------------------------------------------------------------


def route_embed(language: str, route: RouteView, path: RoutePath, rows: Sequence[StopRow], *, app_base: str,
                page: str = "", stopid: str | None = None, alerts: Sequence[dict[str, Any]] = ()) -> discord.Embed:
    """One page (``rows``) of a route's stops."""
    lines = [f"⚠️ {truncate(str(alert.get('title') or ''), 150)}" for alert in alerts[:3]]
    if not any(row.has_realtime for row in path.stops):
        lines.append(f"*{t(language, 'bus.no_realtime')}*")
    if lines:
        lines.append("")
    lines += [stop_line(language, row, highlight=row.stopid == stopid) for row in rows]
    embed = discord.Embed(
        title=truncate(route.heading(language, path), 256),
        description=truncate("\n".join(lines), 4000) or t(language, "common.none"),
        color=EMBED_COLOR,
        url=applinks.route_url(app_base, route.routeid, pathid=path.pathid, stopid=stopid),
    )
    _footer(embed, [regions.region_name(route.region, language), page, *_realtime_notes(language, route)],
            updated_at=route.updated_at)
    return embed


def stop_card_embed(language: str, route: RouteView, path: RoutePath, row: StopRow, *, dest: StopRow | None = None,
                    app_base: str) -> discord.Embed:
    """One stop of one route: every bus on its way, and where the nearest one is."""
    embed = discord.Embed(
        title=truncate(t(language, "bus.stop_detail", stop=row.title(language), route=route.heading(language, path)), 256),
        color=EMBED_COLOR,
        url=applinks.route_url(app_base, route.routeid, pathid=path.pathid, stopid=row.stopid,
                               dest_stopid=dest.stopid if dest else None),
    )
    lines = [f"## {format_eta(language, row.eta, row.message, row.arriving)}"]
    if row.arrivals:
        lines += [
            f"🚌 {arrival_clock(language, arrival.seconds, now=route.built_at)}　{arrival.plate}".rstrip()
            for arrival in row.arrivals[:5]
        ]
    elif row.eta is not None:
        lines.append(f"🚌 {arrival_clock(language, row.eta, now=route.built_at)}")
    if dest is not None:
        ride = ride_seconds(row, dest)
        stops = path.stops.index(dest) - path.stops.index(row)
        lines.append(t(language, "between.ride_to" if ride else "between.stops_to", dest=dest.title(language),
                       stops=stops, minutes=max(1, round((ride or 0) / 60))))
    embed.description = "\n".join(lines)
    index = path.stops.index(row)
    embed.add_field(
        name=t(language, "bus.nearby_stops"),
        value=truncate("\n".join(
            stop_line(language, stop, highlight=stop is row) for stop in path.stops[max(0, index - 4):index + 2]
        ), 1024),
        inline=False,
    )
    _footer(embed, [regions.region_name(route.region, language), *_realtime_notes(language, route)],
            updated_at=route.updated_at)
    return embed


def timetable_embed(language: str, route: RouteView, path: RoutePath, schedule: DaySchedule, *, day: str,
                    clock: str | None = None, operators: Sequence[dict[str, Any]] = (),
                    alerts: Sequence[dict[str, Any]] = (), app_base: str) -> discord.Embed:
    """``clock``: the time now if this is today's schedule, to point out the next departure."""
    embed = discord.Embed(
        title=truncate(f"🕒 {route.heading(language, path)}", 256), color=EMBED_COLOR,
        url=applinks.route_url(app_base, route.routeid, pathid=path.pathid),
    )
    lines = [f"**{day}**"]
    upcoming = schedule.next_after(clock) if clock else None
    if upcoming:
        lines.append(t(language, "schedule.next", time=upcoming))
    if schedule.departures:
        lines.append(t(language, "schedule.from", stop=path.stops[0].title(language) if path.stops else "?"))
        lines += [f"`{hour}`　{'　'.join(minutes)}" for hour, minutes in schedule.by_hour().items()]
    if schedule.headways:
        lines += [
            t(language, "schedule.headway", start=headway.start, end=headway.end, minutes=headway.minutes)
            for headway in schedule.headways
        ]
    if schedule.undated:
        lines.append(f"*{t(language, 'schedule.undated')}*")
    if not schedule:
        lines.append(t(language, "schedule.none"))
    embed.description = truncate("\n".join(lines), 4000)
    for alert in alerts[:3]:
        embed.add_field(name=truncate(f"⚠️ {alert.get('title') or t(language, 'schedule.alert')}", 256),
                        value=truncate(str(alert.get("description") or "—"), 500), inline=False)
    contacts = [
        " ".join(part for part in (local_name(language, str(operator.get("name") or ""), operator.get("name_en")),
                                   str(operator.get("phone") or "")) if part)
        for operator in operators[:6]
    ]
    if contacts:
        embed.add_field(name=t(language, "schedule.operators"), value=truncate("\n".join(contacts), 1024), inline=False)
    return embed


# --- stops -----------------------------------------------------------------------------


def call_line(language: str, call: StopCall, *, with_stop: bool, with_dest: bool) -> str:
    line = f"{eta_badge(language, call.eta, call.message, call.arriving)} **{call.route.title(language)}**"
    direction = call.route.where(language)
    if direction:
        line += f" {direction}"
    if with_stop:
        line += f" ・ {local_name(language, call.stop_name, call.stop_name_en)}"
    if call.dest_stopid is not None:
        key = ("between.ride" if call.ride else "between.stops") + ("_to" if with_dest else "")
        dest = local_name(language, call.dest_name, call.dest_name_en)
        line += f" ・ {t(language, key, dest=dest, stops=call.stops_between, minutes=max(1, round((call.ride or 0) / 60)))}"
    return line


def calls_embed(language: str, title: str, calls: Sequence[StopCall], *, with_stop: bool = False, with_dest: bool = False,
                notes: Sequence[str] = ()) -> discord.Embed:
    """Route directions calling at a stop, or going from one stop to another."""
    lines = [call_line(language, call, with_stop=with_stop, with_dest=with_dest) for call in calls]
    embed = discord.Embed(title=truncate(title, 256), color=EMBED_COLOR,
                          description=truncate("\n".join(lines), 4000) or t(language, "bus.no_calls"))
    _footer(embed, notes, updated_at=time.time())
    return embed


def board_title(language: str, data: StopBoardData) -> str:
    place = data.place
    return f"🚏 {local_name(language, place.name, place.name_en)}｜{regions.region_name(place.region, language)}"


# --- favorites -------------------------------------------------------------------------


def favorite_line(language: str, item: dict[str, Any], snapshots: dict[str, Any]) -> str:
    kind = item.get("type", "boarding")
    if kind == "route":
        return f"🚌 **{item.get('routeName') or item.get('routeId')}**"
    if kind == "station":
        return f"🚏 {item.get('stationName') or item.get('stationId')}"
    seconds, message, arriving = favorite_estimate(item, snapshots.get(str(item.get("routeId"))))
    dest = f" → {item['destinationStopName']}" if item.get("destinationStopName") else ""
    return (f"{eta_badge(language, seconds, message, arriving)} **{item.get('routeName') or item.get('routeId')}** "
            f"{item.get('stopName') or ''}{dest}")


def favorites_embed(language: str, items: Sequence[tuple[str, dict[str, Any]]], snapshots: dict[str, Any], *,
                    page: str = "") -> discord.Embed:
    lines: list[str] = []
    group = None
    for name, item in items:
        if name != group:
            group = name
            lines.append(f"### {truncate(name, 80) or '★'}")
        lines.append(favorite_line(language, item, snapshots))
    embed = discord.Embed(title=t(language, "fav.title"), color=EMBED_COLOR,
                          description=truncate("\n".join(lines), 4000) or t(language, "fav.empty"))
    _footer(embed, [page], updated_at=time.time() if snapshots else None)
    return embed


# --- reminders -------------------------------------------------------------------------


def reminders_embed(language: str, reminders: list[dict[str, Any]], *, chosen: str | None = None) -> discord.Embed:
    embed = discord.Embed(title=t(language, "remind.list_title"), color=EMBED_COLOR)
    if not reminders:
        embed.description = t(language, "remind.list_empty")
        return embed
    lines = []
    for index, reminder in enumerate(reminders, start=1):
        summary = reminder_summary(language, reminder)
        line = f"**{index}.** {f'**{summary}**' if reminder.get('reminder_id') == chosen else summary}"
        status = reminder_status_line(language, reminder)
        if status:
            line += f"\n　　{status}"
        lines.append(line)
    embed.description = truncate("\n".join(lines), 4000)
    return embed


def reminder_fired_embed(language: str, payload: dict[str, Any]) -> discord.Embed:
    # The message may be read later, so say when the bus is due rather than how soon.
    due = arrival_clock(language, int(payload.get("eta_seconds") or 0), now=payload.get("fired_at"))
    return discord.Embed(
        title=truncate(t(language, "remind.fired_title", route=payload.get("route_name") or payload.get("routeid"),
                         stop=payload.get("stop_name") or payload.get("stopid")), 256),
        description=t(language, "remind.fired_body", route=named_route(language, payload), due=due),
        color=0xFB8C00,
    )


def reminder_expired_embed(language: str, payload: dict[str, Any]) -> discord.Embed:
    return discord.Embed(
        title=t(language, "remind.expired_title"),
        description=t(
            language,
            "remind.expired_body",
            route=named_route(language, payload),
            stop=payload.get("stop_name") or payload.get("stopid"),
        ),
        color=0x757575,
    )


# --- trips -----------------------------------------------------------------------------


def trip_embed(language: str, request: dict[str, Any]) -> discord.Embed:
    status = str(request.get("status") or "pending")
    embed = discord.Embed(
        title=truncate(t(language, "track.title", route=named_route(language, request)), 256),
        description=t(
            language,
            "track.body",
            board=(request.get("board_stop") or {}).get("name") or "?",
            dest=(request.get("dest_stop") or {}).get("name") or "?",
            device=request.get("device_name") or request.get("device_id"),
        ),
        color=STATUS_COLORS.get(status, EMBED_COLOR),
    )
    embed.add_field(name=BLANK, value=trip_status_text(language, request), inline=False)
    if status in {"pending", "delivered", "opened"} and request.get("expires_at"):
        embed.set_footer(text=f"ID {request.get('request_id')}")
        embed.add_field(name="⏱", value=discord_time(request.get("expires_at")), inline=True)
    return embed


# --- YouBike ---------------------------------------------------------------------------


def bikes_embed(language: str, title: str, stations: Sequence[dict[str, Any]]) -> discord.Embed:
    embed = discord.Embed(title=truncate(title, 256), color=BIKE_COLOR)
    for station in stations[:10]:
        if station.get("service_status") not in (1, None):
            lines = [t(language, "bike.out_of_service")]
        else:
            lines = [t(language, "bike.line", rent=station.get("available_rent", 0),
                       electric=station.get("available_rent_electric", 0), ret=station.get("available_return", 0))]
        details = []
        if station.get("distance_meters") is not None:
            details.append(t(language, "bike.distance", meters=round(float(station["distance_meters"]))))
        if station.get("address"):
            details.append(truncate(str(station["address"]), 200))
        if station.get("lat") and station.get("lon"):
            url = f"https://www.google.com/maps/search/?api=1&query={station['lat']}%2C{station['lon']}"
            details.append(f"[{t(language, 'bike.map')}]({url})")
        if details:
            lines.append(" ・ ".join(details))
        embed.add_field(name=truncate(bike_station_name(station, language), 256), value="\n".join(lines), inline=False)
    _footer(embed, [], updated_at=time.time())
    return embed
