"""Route and stop arguments: suggestions while typing, and a question when typed text fits several.

Every command takes either a suggestion or plain text, so nobody has to wait for
the list or know which of four "307"s they mean.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Iterable
from typing import TypeVar

import discord
from discord import app_commands

from . import regions
from .formatting import RouteView, build_route_view, truncate
from .i18n import t
from .search import (
    UNMATCHED,
    RouteChoice,
    StopPlace,
    best_place,
    find_stops,
    is_route_id,
    match_tier,
    parse_path_stop,
    parse_stop_value,
)
from .services import favorite_items, favorite_place, within
from .ui import MAX_OPTIONS, Rider, UserError, ask

T = TypeVar("T")

# Discord gives up on suggestions after three seconds.
SUGGEST_WITHIN = 2.3
FAVORITES_WITHIN = 1.0
RECENT = "🕘"
FAVORITE = "⭐"


async def in_time(lookup: Awaitable[T], default: T) -> T:
    """What suggestions are made from, or ``default`` if it would come too late for them."""
    return await within(SUGGEST_WITHIN, lookup, default)


def as_choices(options: Iterable[tuple[str, str]]) -> list[app_commands.Choice[str]]:
    """``(label, value)`` pairs as Discord accepts them: distinct values, at most 25."""
    unique: dict[str, str] = {}
    for label, value in options:
        if 0 < len(value) <= 100:
            unique.setdefault(value, label)
    return [
        app_commands.Choice(name=truncate(label, 100), value=value) for value, label in list(unique.items())[:MAX_OPTIONS]
    ]


# --- what a rider probably wants, before typing anything --------------------------------


async def familiar_routes(rider: Rider) -> list[tuple[str, RouteChoice]]:
    """Recent lookups, then cloud favorites, each with its emoji."""
    found = {choice.routeid: (RECENT, choice) for choice in rider.bot.recent.routes(rider.id)}
    for _, item in favorite_items(await within(FAVORITES_WITHIN, rider.transit.favorites_if_linked(), {})):
        if item.get("routeId"):
            routeid = str(item["routeId"])
            found.setdefault(routeid, (FAVORITE, RouteChoice(routeid, str(item.get("routeName") or routeid))))
    return list(found.values())


async def familiar_places(rider: Rider) -> list[tuple[str, StopPlace]]:
    found = {place.value: (RECENT, place) for place in rider.bot.recent.stops(rider.id)}
    for _, item in favorite_items(await within(FAVORITES_WITHIN, rider.transit.favorites_if_linked(), {})):
        place = favorite_place(item)
        if place is not None:
            found.setdefault(place.value, (FAVORITE, place))
    return list(found.values())


async def home_regions(rider: Rider) -> tuple[str, ...]:
    """Cities the rider has been looking at; failing that (after a restart), those of their favorites."""
    if rider.regions:
        return rider.regions
    items = favorite_items(await within(FAVORITES_WITHIN, rider.transit.favorites_if_linked(), {}))
    codes = Counter(place.region for place in (favorite_place(item) for _, item in items) if place is not None)
    return tuple(code for code, _ in codes.most_common(3) if code in regions.REGIONS)


# --- suggestions while typing -------------------------------------------------------------


async def suggest_routes(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    rider = Rider.of(interaction)
    # At once: together they have to make it in time.
    familiar, found = await asyncio.gather(familiar_routes(rider), in_time(_find_routes(rider, current), []))
    if found:
        return as_choices((choice.label(rider.language), choice.routeid) for choice in found)
    return as_choices(
        (f"{emoji} {choice.label(rider.language)}", choice.routeid)
        for emoji, choice in familiar
        if not current.strip() or match_tier(choice, current) < UNMATCHED
    )


async def _find_routes(rider: Rider, text: str) -> list[RouteChoice]:
    return await rider.transit.find_routes(text, await home_regions(rider)) if text.strip() else []


async def suggest_places(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return await _suggest_places(interaction, current)


async def suggest_ends(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Stops to ride from or to. It rarely matters which "臺中車站(...)" that is, so all of them can be picked at once."""
    return await _suggest_places(interaction, current, every=True)


async def _suggest_places(interaction: discord.Interaction, current: str, *,
                          every: bool = False) -> list[app_commands.Choice[str]]:
    rider, needle, started = Rider.of(interaction), regions.normalize(current), time.monotonic()
    places, home = await asyncio.gather(familiar_places(rider), home_regions(rider))
    familiar = [
        (f"{emoji} {place.label(rider.language)}", place.value)
        for emoji, place in places
        if needle in regions.normalize(place.name)
    ]
    if not needle:
        return as_choices(familiar)
    # The other end of a trip, if already filled in, is the best hint at the city.
    given = [_city_of(str(value)) for value in vars(interaction.namespace).values()]
    near = tuple(dict.fromkeys(code for code in (*given, *home) if code))
    left = SUGGEST_WITHIN - (time.monotonic() - started)
    found = await within(left, rider.transit.find_places(current, near), [])
    options = [(place.label(rider.language), place.value) for place in found] or familiar
    text = regions.without_city(current)
    if every:
        several = [code for code, count in Counter(place.region for place in found).items() if count > 1]
        options = _in_city(rider, "suggest.every", text, several[:3]) + options
    if (not near or len(found) < rider.transit.ENOUGH_PLACES) and not regions.split_region(current)[0]:
        everywhere = sorted((code for code in regions.REGIONS if code != regions.INTERCITY), key=lambda code: regions.rank(code, near))
        options += _in_city(rider, "suggest.in_city", text, everywhere)
    return as_choices(options)


def _in_city(rider: Rider, key: str, text: str, codes: Iterable[str]) -> list[tuple[str, str]]:
    """``text`` limited to one city, the way someone would type it: ``"台北市 市政府"``.

    A command that needs a single stop goes on to ask which one it is.
    """
    return [
        (t(rider.language, key, city=region.name(rider.language), query=text), f"{region.zh} {text}")
        for region in (regions.REGIONS[code] for code in codes if code in regions.REGIONS)
    ]


def _city_of(stop: str) -> str | None:
    """The city in a stop argument, picked or typed, if it names one."""
    region, name = parse_stop_value(stop)
    return region or next(iter(regions.split_region(name)[0]), None)


async def _route_so_far(rider: Rider, interaction: discord.Interaction) -> RouteView | None:
    """The command's ``route`` option, picked or typed, while another option is being filled in."""
    text = str(getattr(interaction.namespace, "route", None) or "")
    if text and not is_route_id(text):
        best, _ = await rider.transit.resolve_route(text, await home_regions(rider))
        text = best.routeid if best else ""
    return build_route_view(await rider.transit.route_static(text), None) if text else None


async def suggest_directions(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    rider = Rider.of(interaction)
    route = await in_time(_route_so_far(rider, interaction), None)
    if route is None:
        return []
    labels = [(route.direction(rider.language, path), path.pathid) for path in route.paths]
    return [
        app_commands.Choice(name=truncate(label, 100), value=pathid)
        for label, pathid in labels[:MAX_OPTIONS]
        if regions.normalize(current) in regions.normalize(label)
    ]


async def suggest_stops(interaction: discord.Interaction, current: str, *, pathid: int | None = None,
                        after: tuple[int, str] | None = None) -> list[app_commands.Choice[str]]:
    """Stops of the route so far. The value ``"{pathid}:{stopid}"`` settles the direction too.

    ``after``: only stops beyond this one, in the same direction.
    """
    rider = Rider.of(interaction)
    route = await in_time(_route_so_far(rider, interaction), None)
    if route is None:
        return []
    needle = regions.normalize(current)
    if after is not None:
        pathid = after[0]
    paths = [path for path in route.paths if pathid is None or path.pathid == pathid]
    options = []
    for path in paths:
        stops = path.stops
        if after is not None:
            seen = next((index for index, row in enumerate(stops) if row.stopid == after[1]), -1)
            stops = stops[seen + 1:]
        direction = f"（{route.direction(rider.language, path)}）" if len(paths) > 1 else ""
        options += [
            (f"{row.seq}. {row.title(rider.language)}{direction}", f"{path.pathid}:{row.stopid}")
            for row in stops
            if needle in regions.normalize(f"{row.name} {row.name_en}")
        ]
    return as_choices(options)


# --- settling an argument -----------------------------------------------------------------
#
# These ask on the interaction's (deferred) response when several things fit, and
# return None if the rider cancels or never answers.


def route_options(choices: Iterable[RouteChoice], language: str) -> list[discord.SelectOption]:
    return [
        discord.SelectOption(label=truncate(choice.title(language), 100), value=choice.routeid,
                             description=truncate(choice.summary(language), 100) or None)
        for choice in choices
    ]


async def pick_route(rider: Rider, interaction: discord.Interaction, text: str) -> str | None:
    """The route ID meant by a suggestion or typed text."""
    text = text.strip()
    if is_route_id(text):
        return text
    best, ranked = await rider.transit.resolve_route(text, await home_regions(rider))
    if best is not None:
        return best.routeid
    if not ranked:
        raise UserError("search.no_route", query=text)
    return await ask(rider, interaction, t(rider.language, "pick.route", query=text), route_options(ranked, rider.language),
                     placeholder=t(rider.language, "pick.route_hint"))


async def pick_stop(rider: Rider, interaction: discord.Interaction, route: RouteView, text: str, *,
                    pathid: int | None = None) -> tuple[int, str] | None:
    """``(pathid, stopid)`` on a loaded route."""
    found = find_stops(route, text, pathid=pathid)
    if not found:
        raise UserError("search.no_stop_on_route", query=text, route=route.name)
    if len(found) == 1:
        path, row = found[0]
        return path.pathid, row.stopid
    options = [
        discord.SelectOption(label=truncate(f"{row.seq}. {row.title(rider.language)}", 100),
                             value=f"{path.pathid}:{row.stopid}",
                             description=truncate(route.direction(rider.language, path), 100) or None)
        for path, row in found
    ]
    return parse_path_stop(await ask(rider, interaction, t(rider.language, "pick.stop", query=text), options,
                                     placeholder=t(rider.language, "pick.stop_hint")))


async def pick_place(rider: Rider, interaction: discord.Interaction, text: str) -> StopPlace | None:
    """A stop by name, wherever it is."""
    region, name = parse_stop_value(text)
    if region is not None:
        return StopPlace(name, region)
    near = await home_regions(rider)
    places = await rider.transit.find_places(text, near)
    if not places:
        raise UserError("search.no_stop", query=text)
    best = best_place(places, regions.split_region(text)[1], near)
    if best is not None:
        return best
    options = [
        discord.SelectOption(label=truncate(place.label(rider.language), 100), value=str(index))
        for index, place in enumerate(places)
    ]
    chosen = await ask(rider, interaction, t(rider.language, "pick.place", query=text), options,
                       placeholder=t(rider.language, "pick.stop_hint"))
    return places[int(chosen)] if chosen is not None else None


async def pick_city(rider: Rider, interaction: discord.Interaction, text: str, *ends: str) -> str | None:
    """The city some stops are in: one of them says so, or the rider has been looking there, or gets asked."""
    named = next((code for code in map(_city_of, ends) if code), None)
    if named is not None:
        return named
    near = await home_regions(rider)
    if near:
        return near[0]
    options = [discord.SelectOption(label=region.name(rider.language), value=region.code) for region in regions.REGIONS.values()]
    return await ask(rider, interaction, text, options, placeholder=t(rider.language, "pick.city_hint"))
