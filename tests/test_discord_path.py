"""The bot through discord.py's real code: gateway events in, API calls out.

``fakes.FakeInteraction`` is only as right as our reading of discord.py. Here the
library itself parses the events, finds the command, button or form they belong
to, and builds the requests; just the HTTP call is replaced.
"""

import asyncio
import gc
import itertools
import logging
import re

import pytest
from discord import app_commands
from discord.webhook.async_ import AsyncWebhookAdapter

from yabus_bot.i18n import t

from .fakes import USER, check_components, check_message
from .world import World, running_bot

COMMAND, COMPONENT, AUTOCOMPLETE, MODAL = 2, 3, 4, 5
REPLY, REPLY_LATER, UPDATE_LATER, UPDATE, SUGGEST, FORM = 4, 5, 6, 7, 8, 9
EPHEMERAL = 64
# The tasks discord.py handles an event in.
HANDLERS = ("CommandTree-invoker", "discord-ui-view-dispatch", "discord-ui-modal-dispatch", "discord-ui-dynamic-item")


class Discord:
    """Feeds events to the bot and keeps the messages its answers add up to."""

    def __init__(self, bot):
        self.bot = bot
        self.locale = "zh-TW"
        self.ids = itertools.count(1000)
        self.messages = {}  # by ID, as last edited
        self.original = {}  # interaction token -> message ID
        self.thinking = set()  # tokens whose message only says "thinking..." so far
        self.callbacks = []
        bot._connection.application_id = 1

    async def request(self, adapter, route, session, *, payload=None, multipart=None, **kwargs):
        if route.path.endswith("/callback"):
            token = route.webhook_token or route.url.split("/")[-2]
            self.callbacks.append(payload)
            if payload["type"] in (REPLY, REPLY_LATER):
                self.original[token] = self._store(payload.get("data") or {})
                if payload["type"] == REPLY_LATER:
                    self.thinking.add(token)
            elif payload["type"] == UPDATE:
                self._edit(self.original[token], payload["data"])
            return {"interaction": {"id": "1", "type": 2, "response_message_id": "1"}}
        token = route.webhook_token
        if route.method == "PATCH":
            message = route.url.rsplit("/", 1)[-1]
            number = self.original[token] if message == "@original" else message
            self.thinking -= {token} if message == "@original" else set()
            self._edit(number, payload)
            return self._message(number)
        assert route.method == "POST", route.url
        if token in self.thinking:  # The first follow-up takes the place of "thinking...".
            self.thinking.remove(token)
            self._edit(self.original[token], payload)
            return self._message(self.original[token])
        return self._message(self._store(payload))

    def _store(self, content):
        number = str(next(self.ids))
        self.messages[number] = {"content": None, "embeds": [], "components": [], "flags": 0, **content}
        return number

    def _edit(self, number, changes):
        self.messages[number].update(changes)
        check_components(self.messages[number].get("components") or [])

    def _message(self, number):
        author = {"id": "1", "username": "YABus", "discriminator": "0", "avatar": None}
        return {"id": number, "channel_id": "5", "author": author, "timestamp": "2026-12-28T00:00:00+00:00",
                "edited_timestamp": None, "tts": False, "mention_everyone": False, "mentions": [], "mention_roles": [],
                "attachments": [], "pinned": False, "type": 0, **self.messages[number],
                "content": self.messages[number]["content"] or ""}

    async def send(self, kind, data, *, on=None):
        """One event, and everything the bot does about it."""
        number = str(next(self.ids))
        event = {"id": number, "application_id": "1", "type": kind, "token": f"token-{number}", "version": 1, "data": data,
                 "user": {"id": str(USER), "username": "rider", "discriminator": "0", "avatar": None}, "locale": self.locale,
                 "attachment_size_limit": 0, "entitlements": [], "authorizing_integration_owners": {}, "context": 1}
        if on is not None:
            event["message"] = self._message(on)
            self.original[event["token"]] = on
        self.bot._connection.parse_interaction_create(event)
        await self.settle()
        return self.original.get(event["token"])

    async def settle(self):
        """Until discord.py has run whatever the event set off."""
        async with asyncio.timeout(5):
            await asyncio.sleep(0.002)
            while [task for task in asyncio.all_tasks() if task.get_name().startswith(HANDLERS)]:
                await asyncio.sleep(0.002)

    async def command(self, name, subcommand=None, /, **options):
        filled = [{"name": key, "type": 3, "value": value} for key, value in options.items()]
        nested = [{"name": subcommand, "type": 1, "options": filled}] if subcommand else filled
        return await self.send(COMMAND, {"id": "9", "name": name, "type": 1, "options": nested})

    def items(self, message):
        """What can be pressed on a message, by the names the views use."""
        return {
            item["custom_id"].rsplit(":", 1)[-1]: item
            for row in self.messages[message]["components"] for item in row["components"]
            if "custom_id" in item and not item.get("disabled")
        }

    def item(self, message, name):
        assert name in self.items(message), f"no {name!r} on message {message}"
        return self.items(message)[name]

    async def press(self, message, name, *values):
        item = self.item(message, name)
        chosen = {"values": list(values)} if values else {}
        return await self.send(COMPONENT, {"custom_id": item["custom_id"], "component_type": item["type"], **chosen}, on=message)

    async def fill_in(self, message, *answers):
        """Submit the form opened last. A text for each text field, a value (or None) for each menu."""
        form = self.callbacks[-1]
        assert form["type"] == FORM
        components = []
        for label, answer in zip(form["data"]["components"], answers, strict=True):
            item = label["component"]
            given = {"values": [answer] if answer else []} if item["type"] == 3 else {"value": answer}
            components.append({"type": 18, "id": 1, "component": {
                "type": item["type"], "custom_id": item["custom_id"], "id": 2, **given}})
        return await self.send(MODAL, {"custom_id": form["data"]["custom_id"], "components": components}, on=message)

    def plausible_answers(self, typed):
        """For each field of the form opened last: ``typed`` by its label, else what it offers."""
        for label in self.callbacks[-1]["data"]["components"]:
            item = label["component"]
            if item["type"] == 3:
                offered = [option["value"] for option in item["options"] if option.get("default")]
                yield offered[0] if offered else item["options"][1]["value"] if item.get("required", True) else None
            else:
                yield typed.get(label["label"], item.get("value") or "")

    async def answering(self, event):
        """``event``, picking the first option of whatever is asked on the way."""
        waiting = asyncio.create_task(event)
        while not waiting.done():
            await asyncio.sleep(0.005)
            asked = next((message for message in self.messages if "choice" in self.items(message)), None)
            if asked is not None:
                await self.press(asked, "choice", self.item(asked, "choice")["options"][0]["value"])
        return await waiting

    def screen(self, message):
        """The name of the view that would answer a press on a message."""
        registered = self.bot._connection._view_store._views[int(message)]
        item = next(iter(self.items(message).values()))
        return type(registered[item["type"], item["custom_id"]].view).__name__

    def newest(self):
        return max(self.messages, key=int)

    def title(self, message):
        return self.messages[message]["embeds"][0]["title"]


@pytest.fixture
async def world():
    return World()


@pytest.fixture
async def discord_side(monkeypatch, caplog, world):
    crashes = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: crashes.append(context))
    async with running_bot(world) as bot:
        await bot._async_setup_hook()  # The part of logging in that needs no network.
        side = Discord(bot)
        monkeypatch.setattr(AsyncWebhookAdapter, "request", lambda adapter, *args, **kwargs: side.request(adapter, *args, **kwargs))
        yield side
    # Failures nobody would see but in the log. A crashed task is reported once it is collected.
    gc.collect()
    assert not crashes
    assert not [record.getMessage() for record in caplog.get_records("call") if record.levelno >= logging.ERROR]


async def test_a_route_from_command_to_card_to_reminder(world, discord_side):
    side = discord_side
    message = await side.command("bus", "route", route="TPE1")
    assert side.callbacks[-1]["type"] == REPLY_LATER and side.title(message) == "307莒光往撫遠街"

    await side.press(message, "next")
    assert side.callbacks[-1]["type"] == UPDATE and "第 2/2 頁" in side.messages[message]["embeds"][0]["footer"]["text"]
    await side.press(message, "previous")
    await side.press(message, "stop", "TPE1|0|4|A4")
    card = side.newest()
    assert side.title(card) == "西門（307莒光往撫遠街）" and side.messages[card]["flags"] == EPHEMERAL

    await side.press(card, "remind")
    await side.fill_in(card, "7", "weekdays", "07:30-09:00", "both")
    assert world.reminders[0]["threshold_minutes"] == 7 and "已建立提醒" in side.messages[side.newest()]["content"]


async def test_a_form_replaces_the_route_on_the_same_message(discord_side):
    side = discord_side
    message = await side.command("bus", "route", route="TPE1")
    await side.press(message, "search")
    await side.fill_in(message, "300", "TXG")
    assert side.callbacks[-1]["type"] == UPDATE_LATER and side.title(message) == "300 往 靜宜大學"
    await side.press(message, "switch")  # The buttons drawn through the form work too.
    assert side.title(message) == "300 往 臺中車站"
    assert side.newest() == message


async def test_a_question_is_asked_and_answered_on_the_same_message(monkeypatch, discord_side):
    side = discord_side
    waiting = asyncio.create_task(side.command("bus", "route", route="307"))
    async with asyncio.timeout(5):
        while not (side.messages and side.messages[side.newest()]["components"]):
            await asyncio.sleep(0.01)
    message = side.newest()
    assert "有好幾條路線" in side.messages[message]["content"]
    await side.press(message, "choice", "TXG307")
    await waiting
    assert side.title(message) == "307 去程" and not side.messages[message]["content"]
    assert side.newest() == message


async def test_menu_opens_new_messages_and_stays(discord_side):
    side = discord_side
    menu = await side.command("bus", "menu")
    assert side.messages[menu]["flags"] == EPHEMERAL
    await side.press(menu, "between")
    opened = await side.fill_in(menu, "板橋前站", "西門", "TPE")
    assert side.callbacks[-1] == {"type": REPLY_LATER, "data": {"flags": EPHEMERAL}}
    assert side.title(side.newest()) == "板橋前站 → 西門｜台北市" and side.title(menu) == "YABus 選單"
    assert opened is not None


async def test_errors_come_back_as_messages(world, discord_side):
    side = discord_side
    await side.command("bus", "route", route="沒有這條")
    assert "找不到「沒有這條」" in side.messages[side.newest()]["content"]
    world.linked = False
    await side.command("bus", "favorites")
    assert "還沒有連結" in side.messages[side.newest()]["content"]
    await side.press(side.newest(), "link")
    assert side.title(side.newest()) == "連結 YABus 帳號"


async def test_suggestions_are_answered(discord_side):
    side = discord_side
    typing = {"id": "9", "name": "bus", "type": 1, "options": [
        {"name": "route", "type": 1, "options": [{"name": "route", "type": 3, "value": "300", "focused": True}]}]}
    await side.send(AUTOCOMPLETE, typing)
    assert side.callbacks[-1] == {"type": SUGGEST, "data": {"choices": [
        {"name": "300｜台中市｜靜宜大學 ↔ 臺中車站", "value": "TXG300"}]}}


async def test_a_reminder_still_opens_its_stop_after_a_restart(world, discord_side):
    from yabus_bot.views.stops import StopNowButton

    side = discord_side
    side.bot.add_dynamic_items(StopNowButton)  # As at every start; the message is from before it.
    button = {"type": 2, "style": 2, "label": "現在到哪了", "custom_id": "stop:TPE1:0:A4"}
    reminder = side._store({"components": [{"type": 1, "components": [button]}]})
    pressed = {"custom_id": button["custom_id"], "component_type": 2}
    await side.send(COMPONENT, pressed, on=reminder)
    card = side.newest()
    assert side.title(card) == "西門（307莒光往撫遠街）" and side.messages[card]["flags"] == EPHEMERAL
    await side.press(card, "refresh")
    assert side.title(card) == "西門（307莒光往撫遠街）"
    world.routes["TPE1"]["paths"][0]["stops"].pop(3)
    side.bot.transit.cache._entries.clear()
    await side.send(COMPONENT, pressed, on=reminder)
    assert "已經沒有這個站牌" in side.messages[side.newest()]["content"]


async def test_live_updates_reach_the_message(monkeypatch, world, discord_side):
    from yabus_bot.ui import LiveView

    monkeypatch.setattr(LiveView, "LIVE_EVERY", 0.03)
    side = discord_side
    side.bot.transit.REALTIME_TTL = 0
    message = await side.command("bus", "route", route="TPE1")
    await side.press(message, "live")
    world.eta = 1500
    await asyncio.sleep(0.15)
    assert "25 分" in side.messages[message]["embeds"][0]["description"]
    old = side.item(message, "next")["custom_id"]
    await asyncio.sleep(0.1)
    assert side.item(message, "next")["custom_id"] == old  # A press sent meanwhile still finds its button.
    await side.press(message, "next")
    assert "第 2/2 頁" in side.messages[message]["embeds"][0]["footer"]["text"]
    await side.press(message, "live")
    await asyncio.sleep(0.05)
    assert side.item(message, "live")["label"] == "自動更新"


# What to type into a form, by the string its field is labelled with.
TYPED = {"search.route": "300", "search.stop": "西門", "search.bike": "西門", "between.origin": "板橋前站", "between.dest": "西門"}


@pytest.mark.parametrize(("locale", "language"), [("zh-TW", "zh-TW"), ("en-US", "en")])
async def test_everything_that_can_be_pressed_works(world, discord_side, locale, language):
    """Each command, and each button, menu and form of each screen that can be reached from them."""
    side = discord_side
    side.locale = locale
    typed = {t(language, key): text for key, text in TYPED.items()}
    world.favorites = {"groups": {"通勤": [
        {"type": "boarding", "routeId": "TPE1", "routeName": "307", "pathId": 0, "rawStopId": "A4", "stopName": "西門"},
        {"type": "station", "provider": "tpe", "stationId": "1", "stationName": "西門"},
    ]}}
    for number in range(30):  # Enough at one stop for pages and a filter.
        world.routes[f"TPE9{number}"] = {**world.routes["TPE3"], "name": f"紅{number}"}
    every_day = dict.fromkeys(("mon", "tue", "wed", "thu", "fri", "sat", "sun"), 1)
    world.schedules["TXG300"] = [
        {"direction": 0, "kind": "timetable", "service_days": every_day, "payload": {"stop_times": [{"departure": "06:00"}]}}]
    world.devices.append({"device_id": "8", "device_name": "平板", "can_start_trip": True})
    commands = {
        "bus route": {"route": "TPE1"}, "bus stop": {"name": "TPE:西門"}, "bus schedule": {"route": "TXG300"},
        "bus between": {"from": "TPE:板橋前站", "to": "TPE:西門"}, "bus favorites": {}, "youbike": {"query": "台北 西門"},
        "remind add": {"route": "TPE1", "stop": "0:A4"}, "remind toggle": {"reminder": "rem_1"}, "remind list": {},
        "track": {"route": "TPE1", "board": "0:A4", "dest": "0:A5"}, "bus menu": {},
        "yabus link": {}, "yabus status": {}, "yabus help": {}, "yabus about": {},
        "remind delete": {"reminder": "rem_1"}, "yabus unlink": {},  # Last, as they take away what the others need.
    }
    assert set(commands) == {
        command.qualified_name for command in side.bot.tree.walk_commands() if isinstance(command, app_commands.Command)}

    async def run(name):
        answer = await side.command(*name.split(), **commands[name])
        shown = side.messages[answer]
        assert shown["content"] or shown["embeds"], f"/{name} said nothing"

    for name in list(commands)[:-2]:
        await run(name)

    done = set()

    def untried():
        for message in sorted(side.messages, key=int):
            for name, item in side.items(message).items():
                for position in ((0, -1) if item["type"] == 3 else (None,)):
                    if (side.screen(message), name, position) not in done:
                        return message, name, position
        return None

    while (step := untried()) is not None:
        message, name, position = step
        done.add((side.screen(message), name, position))
        before = len(side.callbacks)
        values = [] if position is None else [side.item(message, name)["options"][position]["value"]]
        await side.answering(side.press(message, name, *values))
        assert len(side.callbacks) > before, f"nothing happened: {step}"
        if side.callbacks[-1]["type"] == FORM:
            await side.answering(side.fill_in(message, *side.plausible_answers(typed)))
        assert not side.thinking, step
        for shown in side.messages.values():
            assert not re.search(rf"⚠️|{re.escape(t(language, 'error.generic'))}", shown["content"] or ""), step
            if language == "en":
                labels = [item.get("label") or item.get("placeholder") or "" for row in shown["components"] for item in row["components"]]
                assert not re.search(r"[\u4e00-\u9fff]", "".join(labels)), labels
    assert {screen for screen, *_ in done} == {
        "RouteBrowser", "StopCard", "StopBoard", "DirectBoard", "TimetableView", "BikeBoard", "FavoritesBoard",
        "ReminderManager", "MainMenu", "DevicePicker", "TripControls"}
    world.reminders = [world.reminder("rem_1", {"routeid": "TPE1", "pathid": 0, "stopid": "A4", "threshold_minutes": 5,
                                                "channels": ["app"], "schedule": {"once_minutes": 60}})]
    for name in list(commands)[-2:]:
        await run(name)
    assert world.reminders == [] and not world.linked


def test_the_checks_themselves_work():
    with pytest.raises(AssertionError):
        check_message(content="")
    option = {"label": "x", "value": "same"}
    with pytest.raises(AssertionError):
        check_components([{"components": [{"type": 3, "custom_id": "a", "options": [option, option]}]}])
