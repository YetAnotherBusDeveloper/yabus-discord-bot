"""A little BusAPI for tests: a few routes, answered in the shapes the real one uses."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import unquote

import httpx

from yabus_bot.bot import EXTENSIONS, YABusBot
from yabus_bot.busapi import BusAPIClient
from yabus_bot.config import BotConfig

from .fakes import USER

TOKEN = "unit-test-service-token"


def stops(prefix: str, names: list[str], lat: float = 25.04, lon: float = 121.5) -> list[dict[str, Any]]:
    return [
        {"seq": index, "stopid": f"{prefix}{index}", "name": name, "name_en": f"Stop {name}",
         "lat": round(lat + index * 0.01, 4), "lon": lon}
        for index, name in enumerate(names, start=1)
    ]


OUTBOUND = ["板橋前站", "新月橋", "江子翠", "西門", "臺北車站", *[f"第{number}站" for number in range(6, 26)], "撫遠街"]
HOMEBOUND = ["撫遠街", "臺北車站", "西門", "江子翠", "板橋前站"]


def routes() -> dict[str, dict[str, Any]]:
    loop = stops("T", ["臺中車站", "科博館", "靜宜大學"], 24.13, 120.68)
    return {
        # Taipei publishes each direction as a route of its own.
        "TPE1": {"name": "307莒光往撫遠街", "name_en": "307", "paths": [
            {"pathid": 0, "name": "撫遠街", "name_en": "Fuyuan St.", "stops": stops("A", OUTBOUND)}]},
        "TPE2": {"name": "307莒光往板橋前站", "name_en": "307", "paths": [
            {"pathid": 1, "name": "板橋前站", "name_en": "Banqiao", "stops": stops("B", HOMEBOUND)}]},
        "TPE3": {"name": "307西藏往撫遠街", "name_en": "307", "paths": [
            {"pathid": 0, "name": "撫遠街", "name_en": "Fuyuan St.", "stops": stops("C", ["板橋前站", "西門", "撫遠街"])}]},
        "NWT9": {"name": "9", "name_en": "9", "paths": [
            {"pathid": 0, "name": "西門", "name_en": "Ximen", "stops": stops("N", ["江子翠", "西門"])}]},
        "TXG300": {"name": "300", "name_en": "300", "paths": [
            {"pathid": 0, "name": "靜宜大學", "name_en": "Providence University", "stops": loop},
            {"pathid": 1, "name": "臺中車站", "name_en": "Taichung Station",
             "stops": stops("U", ["靜宜大學", "科博館", "臺中車站"], 24.2, 120.6)}]},
        # A loop calls at its terminal twice, under one stop ID.
        "TXG307": {"name": "307", "name_en": "307", "paths": [
            {"pathid": 0, "name": "Unknown", "name_en": "", "stops": [*loop, {**loop[0], "seq": 4}]}]},
    }


class World:
    """Answers the bot's requests and remembers them."""

    def __init__(self) -> None:
        self.routes = routes()
        self.requests: list[httpx.Request] = []
        self.down: set[str] = set()  # paths (or parts of them) that answer 503
        self.linked = True
        self.favorites: dict[str, Any] = {"groups": {}}
        self.reminders: list[dict[str, Any]] = []
        self.devices: list[dict[str, Any]] = [{"device_id": "7", "device_name": "Pixel", "can_start_trip": True}]
        self.trips: list[dict[str, Any]] = []
        self.alerts: dict[str, list[dict[str, Any]]] = {}
        self.schedules: dict[str, list[dict[str, Any]]] = {}
        self.eta = 300  # of the first stop of every route; the next ones follow a minute apart

    def paths(self) -> list[str]:
        return [request.url.path.removeprefix("/api/v1") for request in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = unquote(request.url.path).removeprefix("/api/v1")
        if any(part in path for part in self.down):
            return httpx.Response(503, json={"detail": "down"})
        status, body = self.answer(request.method, path.strip("/").split("/"), dict(request.url.params), request)
        return httpx.Response(status, json=body)

    def answer(self, method: str, path: list[str], params: dict[str, str], request: httpx.Request) -> tuple[int, Any]:
        match path:
            case ["routes"]:
                return 200, self.search(params["query"])
            case ["cities", city, "routes"]:
                return 200, self.search(params["query"], city)
            case ["routes", routeid, what]:
                if routeid not in self.routes:
                    return 404, {"detail": f"Route {routeid} was not found."}
                return 200, {
                    "stops": lambda: {"routeid": routeid, **self.routes[routeid]},
                    "realtime": lambda: self.snapshot(routeid),
                    "schedule": lambda: self.schedules.get(routeid, []),
                    "operators": lambda: [{"name": "臺北客運", "name_en": "Taipei Bus", "phone": "0800-003-307"}],
                    "alerts": lambda: {"routeid": routeid, "alerts": self.alerts.get(routeid, [])},
                }[what]()
            case ["batchroutes", ids, "realtime"]:
                return 200, {"routes": {routeid: self.snapshot(routeid) for routeid in ids.split(",")}}
            case ["stops", "search"]:
                cities = params["cities"].split(",") if "cities" in params else None
                return 200, self.search_stops(params["query"], cities)[: int(params["limit"])]
            case ["holidays"]:
                return 200, {"holidays": [{"date": f"{params['year']}-01-01", "isHoliday": True}]}
            case ["bike", "stations"]:
                return 200, self.bikes(params)
            case ["account", *rest]:
                if not self.linked:
                    return 403, {"detail": "Not linked", "code": "not_linked"}
                return self.account(method, rest, json.loads(request.content) if request.content else {})
            case ["integrations", "discord", "link-requests"]:
                return 201, {"url": "https://busapp.test/account#discord_link=code", "expires_at": 2_000_000_000}
            case ["integrations", "discord", "unlink"]:
                was, self.linked = self.linked, False
                return 200, {"revoked": was}
        raise AssertionError(f"unexpected request: {method} {request.url}")

    def search(self, query: str, city: str | None = None) -> list[dict[str, Any]]:
        return [
            {"routeid": routeid, "route_name": route["name"], "route_name_en": route["name_en"],
             "pathid": route["paths"][0]["pathid"], "path_name": " / ".join(p["name"] for p in route["paths"]),
             "path_name_en": " / ".join(p["name_en"] for p in route["paths"])}
            for routeid, route in self.routes.items()
            if (city is None or routeid.startswith(city))
            and any(query.casefold() in name.casefold() for name in (route["name"], *(p["name"] for p in route["paths"])))
        ]

    def search_stops(self, query: str, cities: list[str] | None) -> list[dict[str, Any]]:
        """One row per route direction, exact names first, as BusAPI ranks them."""
        rows = []
        needle = query.replace("臺", "台")
        for routeid, route in self.routes.items():
            for path in route["paths"]:
                hits = [stop for stop in path["stops"] if needle in stop["name"].replace("臺", "台")]
                if hits and (cities is None or routeid[:3] in cities):
                    best = min(hits, key=lambda stop: (len(stop["name"]), stop["seq"]))
                    rows.append({
                        "routeid": routeid, "route_name": route["name"], "route_name_en": route["name_en"],
                        "pathid": path["pathid"], "path_name": path["name"], "path_name_en": path["name_en"],
                        "stopid": best["stopid"], "stop_name": best["name"], "stop_name_en": best["name_en"],
                        "seq": best["seq"], "lat": best["lat"], "lon": best["lon"], "city_code": routeid[:3],
                    })
        return sorted(rows, key=lambda row: len(row["stop_name"]))

    def snapshot(self, routeid: str) -> dict[str, Any]:
        now = int(time.time())
        return {"routeid": routeid, "eta_reference_at": now, "stale": False, "paths": [
            {"pathid": path["pathid"], "stops": [
                {"stopid": stop["stopid"], "eta": self.eta + index * 60, "message": "", "buses": [],
                 "etas": [{"plate": f"{routeid}-88", "eta": self.eta + index * 60, "is_arriving": False}]}
                for index, stop in enumerate(path["stops"])
            ]}
            for path in self.routes[routeid]["paths"]
        ]}

    def bikes(self, params: dict[str, str]) -> list[dict[str, Any]]:
        if params["city"] != "Taipei":
            return []
        station = {"name": "YouBike2.0_捷運西門站", "name_en": "YouBike2.0_MRT Ximen", "address": "中華路", "lat": 25.08,
                   "lon": 121.5, "available_rent": 5, "available_rent_electric": 1, "available_return": 9, "service_status": 1}
        return [{**station, "distance_meters": 80.4}] if "lat" in params else [station]

    def account(self, method: str, path: list[str], body: dict[str, Any]) -> tuple[int, Any]:
        match method, path:
            case "GET", ["integrations", "status"]:
                return 200, {"linked": True, "display_name": "Rider", "scopes": ["favorites:read"]}
            case "GET", ["favorites"]:
                return 200, self.favorites
            case "GET", ["devices", "targets"]:
                return 200, {"devices": self.devices}
            case "GET", ["reminders"]:
                return 200, {"reminders": self.reminders}
            case "POST", ["reminders"]:
                self.reminders.append(self.reminder(f"rem_{len(self.reminders) + 1}", body))
                return 201, self.reminders[-1]
            case "PATCH", ["reminders", reminder_id]:
                reminder = next(item for item in self.reminders if item["reminder_id"] == reminder_id)
                schedule = {"schedule": _schedule(body["schedule"])} if "schedule" in body else {}
                reminder.update({**body, **schedule})
                return 200, reminder
            case "DELETE", ["reminders", reminder_id]:
                self.reminders = [item for item in self.reminders if item["reminder_id"] != reminder_id]
                return 204, None
            case "POST", ["trip-requests"]:
                self.trips.append(body)
                return 201, {**body, "request_id": f"tr_{len(self.trips)}", "status": "pending", "push_status": "sent",
                             "route_name": self.routes[body["routeid"]]["name"], "path_name": "撫遠街",
                             "app_link": "/route/tpe/1", "expires_at": 2_000_000_000}
            case "POST", ["trip-requests", request_id, "cancel"]:
                return 200, {"request_id": request_id, "status": "cancelled", "route_name": "307", "path_name": "撫遠街"}
        raise AssertionError(f"unexpected account request: {method} {path}")

    def reminder(self, reminder_id: str, body: dict[str, Any]) -> dict[str, Any]:
        route = self.routes[body["routeid"]]
        path = next(path for path in route["paths"] if path["pathid"] == body["pathid"])
        stop = next(stop for stop in path["stops"] if stop["stopid"] == body["stopid"])
        return {**body, "reminder_id": reminder_id, "enabled": True, "route_name": route["name"], "path_name": path["name"],
                "stop_name": stop["name"], "schedule": _schedule(body["schedule"]), "warnings": []}


def _schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    if "once_minutes" in schedule:
        return {"type": "once", "until": int(time.time()) + schedule["once_minutes"] * 60}
    return {"type": "weekly", **schedule}


@asynccontextmanager
async def running_bot(world: World, *, token: str = TOKEN) -> AsyncIterator[YABusBot]:
    """The real bot with its commands, connected to ``world`` and never to Discord."""
    config = BotConfig(discord_token="", busapi_base_url="https://busapi.test", busapi_service_token=token)
    api = BusAPIClient(config.busapi_base_url, service_token=token, transport=httpx.MockTransport(world))
    bot = YABusBot(config, api=api)
    for extension in EXTENSIONS:
        await bot.load_extension(extension)
    try:
        yield bot
    finally:
        for view in list(bot.live_views.values()):
            view.stop_live()
        await api.aclose()


async def run(bot: YABusBot, command: str, *, locale: str = "zh-TW", user: int = USER, **options: Any) -> Any:
    """Invoke a slash command as Discord would, errors included."""
    from discord import app_commands

    from .fakes import FakeInteraction

    interaction = FakeInteraction(bot, locale=locale, user=user, options=options)
    found = next(item for item in bot.tree.walk_commands() if item.qualified_name == command)
    try:
        await found.callback(found.binding, interaction, **options)
    except Exception as exc:  # noqa: BLE001
        await bot.tree.on_error(interaction, app_commands.CommandInvokeError(found, exc))
    return interaction


async def suggest(bot: YABusBot, command: str, option: str, text: str, *, locale: str = "zh-TW", **filled: Any) -> list[Any]:
    """What Discord would list while ``option`` is being typed."""
    from .fakes import FakeInteraction

    found = next(item for item in bot.tree.walk_commands() if item.qualified_name == command)
    callback = found._params[option].autocomplete
    interaction = FakeInteraction(bot, locale=locale, options={**filled, option: text})
    choices = await (callback(found.binding, interaction, text) if callback.pass_command_binding else callback(interaction, text))
    assert len(choices) <= 25
    for choice in choices:
        assert 1 <= len(choice.name) <= 100
        assert not isinstance(choice.value, str) or 1 <= len(choice.value) <= 100
    return choices
