"""Embed builders. Pure functions of data, so they are unit-testable offline."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import discord

from . import applinks
from .formatting import (
    EMBED_COLOR,
    RouteView,
    bike_station_name,
    bucket_estimate,
    discord_time,
    format_eta,
    page_count,
    reminder_status_line,
    reminder_summary,
    route_page_lines,
    trip_status_text,
    truncate,
)
from .i18n import t

STATUS_COLORS = {
    "started": 0x43A047,
    "declined": 0xE53935,
    "failed": 0xE53935,
    "expired": 0x757575,
    "cancelled": 0x757575,
    "superseded": 0x757575,
}


def route_embed(
    language: str,
    view: RouteView,
    *,
    pathid: int,
    page: int,
    per_page: int,
    app_base: str,
    highlight_stopid: str | None = None,
) -> discord.Embed:
    path = view.path(pathid) or (view.paths[0] if view.paths else None)
    if path is None:
        return discord.Embed(title=view.name, description=t(language, "common.none"), color=EMBED_COLOR)
    lines = route_page_lines(language, path, page=page, per_page=per_page, highlight_stopid=highlight_stopid)
    if not any(row.has_realtime for row in path.stops):
        lines.insert(0, f"*{t(language, 'bus.no_realtime')}*")
    embed = discord.Embed(
        title=truncate(t(language, "bus.route_title", route=view.name, direction=path.name), 256),
        description=truncate("\n".join(lines) or t(language, "common.none"), 4000),
        color=EMBED_COLOR,
        url=applinks.route_url(app_base, view.routeid, pathid=path.pathid, stopid=highlight_stopid),
    )
    footer = [t(language, "common.page", page=page + 1, pages=page_count(len(path.stops), per_page))]
    if view.stale:
        footer.append(t(language, "bus.stale"))
    embed.set_footer(text=" ・ ".join(footer))
    if view.updated_at:
        embed.timestamp = datetime.fromtimestamp(view.updated_at, tz=timezone.utc)
    return embed


def stop_detail_embed(language: str, view: RouteView, *, pathid: int, stopid: str, snapshot: dict[str, Any] | None,
                      app_base: str) -> discord.Embed:
    path = view.path(pathid)
    row = next((stop for stop in path.stops if stop.stopid == stopid), None) if path else None
    name = row.name if row else stopid
    embed = discord.Embed(
        title=truncate(t(language, "bus.stop_detail", stop=name, route=view.name, direction=path.name if path else pathid), 256),
        color=EMBED_COLOR,
        url=applinks.route_url(app_base, view.routeid, pathid=pathid, stopid=stopid),
    )
    if row is None:
        embed.description = t(language, "common.none")
        return embed
    embed.description = f"## {format_eta(language, row.eta, row.message, row.arriving)}"
    bucket = None
    for snapshot_path in (snapshot or {}).get("paths") or []:
        if snapshot_path.get("pathid") == pathid:
            bucket = next((stop for stop in snapshot_path.get("stops") or [] if str(stop.get("stopid")) == stopid), None)
    vehicles = []
    if bucket:
        for entry in sorted((bucket.get("etas") or []), key=lambda item: item.get("eta") if item.get("eta") is not None else 10**9):
            single = {"eta": entry.get("eta"), "eta_reference_at": bucket.get("eta_reference_at")}
            seconds, _ = bucket_estimate(single, reference_at=(snapshot or {}).get("eta_reference_at"))
            plate = entry.get("plate") or "?"
            vehicles.append(f"`{format_eta(language, seconds, '', bool(entry.get('is_arriving'))):>6}` {plate}")
    if row.plates:
        vehicles.insert(0, "🚌 " + "、".join(row.plates))
    if vehicles:
        embed.add_field(name=t(language, "bus.vehicles"), value=truncate("\n".join(vehicles[:10]), 1024), inline=False)
    # Neighbouring stops give context (where is the bus now?).
    if path:
        index = path.stops.index(row)
        nearby = path.stops[max(0, index - 3): index + 2]
        embed.add_field(
            name="​",
            value="\n".join(
                f"{'➡️' if stop.stopid == stopid else '・'} `{format_eta(language, stop.eta, stop.message, stop.arriving):>6}` {stop.name}{' 🚌' if stop.plates else ''}"
                for stop in nearby
            ),
            inline=False,
        )
    return embed


def stop_results_embed(language: str, query: str, rows: list[dict[str, Any]]) -> discord.Embed:
    """``rows``: dicts with route_name, path_name, stop_name, eta, message, arriving, city."""
    if not rows:
        return discord.Embed(description=t(language, "bus.no_stop_results", query=query), color=EMBED_COLOR)
    names = {row["stop_name"] for row in rows}
    lines = []
    for row in rows:
        eta = format_eta(language, row.get("eta"), row.get("message", ""), row.get("arriving", False))
        suffix = f" ・ {row['stop_name']}" if len(names) > 1 else ""
        lines.append(f"`{eta:>6}` **{row['route_name']}** → {row['path_name']}{suffix}")
    return discord.Embed(
        title=truncate(t(language, "bus.stop_results", query=query), 256),
        description=truncate("\n".join(lines), 4000),
        color=EMBED_COLOR,
    )


def favorites_embed(language: str, groups: list[tuple[str, list[str]]], *, more: int = 0) -> discord.Embed:
    embed = discord.Embed(title=t(language, "fav.title"), color=EMBED_COLOR)
    if not groups:
        embed.description = t(language, "fav.empty")
        return embed
    for name, lines in groups[:25]:
        embed.add_field(name=truncate(name or "★", 256), value=truncate("\n".join(lines) or "-", 1024), inline=False)
    if more:
        embed.set_footer(text=t(language, "fav.more", count=more))
    return embed


def reminders_embed(language: str, reminders: list[dict[str, Any]]) -> discord.Embed:
    embed = discord.Embed(title=t(language, "remind.list_title"), color=EMBED_COLOR)
    if not reminders:
        embed.description = t(language, "remind.list_empty")
        return embed
    lines = []
    for index, reminder in enumerate(reminders, start=1):
        line = f"**{index}.** {reminder_summary(language, reminder)}"
        status = reminder_status_line(language, reminder)
        if status:
            line += f"\n　　{status}"
        lines.append(line)
    embed.description = truncate("\n".join(lines), 4000)
    return embed


def trip_embed(language: str, request: dict[str, Any]) -> discord.Embed:
    status = str(request.get("status") or "pending")
    embed = discord.Embed(
        title=truncate(
            t(language, "track.title", route=request.get("route_name") or request.get("routeid"),
              direction=request.get("path_name") or request.get("pathid")),
            256,
        ),
        description=t(
            language,
            "track.body",
            board=(request.get("board_stop") or {}).get("name") or "?",
            dest=(request.get("dest_stop") or {}).get("name") or "?",
            device=request.get("device_name") or request.get("device_id"),
        ),
        color=STATUS_COLORS.get(status, EMBED_COLOR),
    )
    embed.add_field(name="​", value=trip_status_text(language, request), inline=False)
    if status in {"pending", "delivered", "opened"} and request.get("expires_at"):
        embed.set_footer(text=f"ID {request.get('request_id')}")
        embed.add_field(name="⏱", value=discord_time(request.get("expires_at")), inline=True)
    return embed


def reminder_fired_embed(language: str, payload: dict[str, Any]) -> discord.Embed:
    eta_seconds = payload.get("eta_seconds")
    embed = discord.Embed(
        title=truncate(t(language, "remind.fired_title", route=payload.get("route_name") or payload.get("routeid"),
                         stop=payload.get("stop_name") or payload.get("stopid")), 256),
        description=t(language, "remind.fired_body", direction=payload.get("path_name") or payload.get("pathid"),
                      eta=format_eta(language, eta_seconds)),
        color=0xFB8C00,
    )
    if payload.get("fired_at"):
        embed.add_field(name="​", value=discord_time(payload.get("fired_at"), "T"), inline=True)
    return embed


def reminder_expired_embed(language: str, payload: dict[str, Any]) -> discord.Embed:
    return discord.Embed(
        title=t(language, "remind.expired_title"),
        description=t(
            language,
            "remind.expired_body",
            route=payload.get("route_name") or payload.get("routeid"),
            direction=payload.get("path_name") or payload.get("pathid"),
            stop=payload.get("stop_name") or payload.get("stopid"),
        ),
        color=0x757575,
    )


def bike_embed(language: str, query: str, stations: list[dict[str, Any]]) -> discord.Embed:
    if not stations:
        return discord.Embed(description=t(language, "bike.none", query=query), color=0xF9A825)
    embed = discord.Embed(title=truncate(t(language, "bike.title", query=query), 256), color=0xF9A825)
    for station in stations[:10]:
        if station.get("service_status") not in (1, None):
            value = t(language, "bike.out_of_service")
        else:
            value = t(
                language,
                "bike.line",
                rent=station.get("available_rent", 0),
                electric=station.get("available_rent_electric", 0),
                ret=station.get("available_return", 0),
            )
        address = station.get("address")
        if address:
            value += f"\n{truncate(str(address), 200)}"
        embed.add_field(name=truncate(bike_station_name(station), 256), value=value, inline=False)
    return embed
