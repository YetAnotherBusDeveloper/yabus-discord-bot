"""Every screen, driven the way a rider would, against an in-memory BusAPI."""

import asyncio
import re
import time

import pytest

from yabus_bot.services import TransitData
from yabus_bot.ui import LiveView, Rider
from yabus_bot.views.stops import open_card as open_stop

from .fakes import USER, FakeInteraction, part, press, submit
from .world import World, run, running_bot


@pytest.fixture
async def world():
    return World()


@pytest.fixture
async def bot(world):
    async with running_bot(world) as bot:
        yield bot


async def answer(waiting, bot, value):
    """Pick ``value`` in the question a command asks while it waits."""
    interaction = await _question(waiting)
    return await press(bot, interaction.view, "choice", value)


async def _question(waiting):
    for _ in range(200):
        await asyncio.sleep(0.01)
        if waiting.interaction is not None and part(waiting.interaction.screen.get("view") or _Nothing, "choice"):
            return waiting.interaction
    raise AssertionError("nothing was asked")


class _Nothing:
    children = ()


class Waiting:
    """A command running in the background, with its interaction at hand."""

    def __init__(self, monkeypatch, bot, command, **options):
        from tests import world as module

        self.interaction = None

        class Seen(FakeInteraction):
            def __init__(inner, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.interaction = self.interaction or inner

        monkeypatch.setattr("tests.fakes.FakeInteraction", Seen)
        self.task = asyncio.create_task(module.run(bot, command, **options))


# --- /bus route --------------------------------------------------------------------------


async def test_a_route_opens_on_its_first_page_with_everything_at_hand(bot):
    shown = await run(bot, "bus route", route="TPE1")
    assert shown.deferred == {"ephemeral": False, "thinking": True}
    assert shown.embed.title == "307莒光往撫遠街"  # Not "307莒光往撫遠街 往 撫遠街".
    assert "第 1/2 頁" in shown.embed.footer.text and "台北市" in shown.embed.footer.text
    assert len(shown.embed.description.splitlines()) == 20
    assert [option.value for option in part(shown.view, "related").options] == ["TPE2", "TPE3"]
    assert part(shown.view, "previous").disabled and not part(shown.view, "next").disabled


async def test_a_stop_can_be_picked_by_name_and_turns_to_its_page(bot):
    shown = await run(bot, "bus route", route="307莒光往撫遠街", stop="撫遠街")
    assert "**撫遠街**" in shown.embed.description and "第 2/2 頁" in shown.embed.footer.text
    missing = await run(bot, "bus route", route="TPE1", stop="科博館")
    assert missing.sent[0]["content"] == "307莒光往撫遠街 沒有停靠「科博館」。"


async def test_unclear_routes_are_asked_about(monkeypatch, bot):
    waiting = Waiting(monkeypatch, bot, "bus route", route="307")
    await answer(waiting, bot, "TXG307")
    shown = await waiting.task
    assert shown.embed.title == "307 去程" and shown.screen["content"] is None
    # From now on 307 means the one in Taichung.
    assert (await run(bot, "bus route", route="307")).embed.title == "307 去程"


async def test_a_question_can_be_called_off(monkeypatch, bot):
    waiting = Waiting(monkeypatch, bot, "bus route", route="307")
    interaction = await _question(waiting)
    cancelled = await press(bot, interaction.view, "cancel")
    await waiting.task
    assert cancelled.screen == {"content": "已取消。", "view": None}


async def test_a_question_nobody_answers_gives_the_message_back(monkeypatch, bot):
    from yabus_bot import ui

    real = ui.ChoicePrompt.__init__

    def impatient(self, *args, **kwargs):
        real(self, *args, **kwargs)
        # What discord.py's timeout task does once the time is up.
        asyncio.get_running_loop().call_later(0.03, self._dispatch_timeout)

    monkeypatch.setattr(ui.ChoicePrompt, "__init__", impatient)
    asked = await run(bot, "bus route", route="307")
    assert asked.screen["content"] == "等了一段時間沒有選擇，已取消。" and asked.view is None
    browser = (await run(bot, "bus route", route="TPE1")).view
    form = (await press(bot, browser, "search")).modal
    ignored = await submit(bot, form, ["307"], ["TPE"])
    assert ignored.embed.title == "307莒光往撫遠街" and ignored.view is browser and ignored.screen["content"] is None


async def test_unknown_routes_get_advice_instead_of_silence(bot):
    shown = await run(bot, "bus route", route="沒有這條")
    assert "找不到「沒有這條」" in shown.sent[0]["content"] and "台中 300" in shown.sent[0]["content"]


async def test_paging_and_picking_a_stop(bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    turned = await press(bot, browser, "next")
    assert "第 2/2 頁" in turned.embed.footer.text and part(browser, "next").disabled
    first = part(browser, "stop").options[0]
    assert (first.value, first.label) == ("TPE1|0|21|A21", "21. 第21站")
    await press(bot, browser, "previous")
    picked = await press(bot, browser, "stop", "TPE1|0|4|A4")
    assert "**西門**" in picked.embed.description
    card = picked.sent[0]
    assert card["ephemeral"] and card["embed"].title == "西門（307莒光往撫遠街）"
    lines = card["embed"].description.splitlines()
    assert re.fullmatch(r"## [78] 分", lines[0]) and re.fullmatch(r"🚌 <t:\d+:t>（<t:\d+:R>）　TPE1-88", lines[1])


async def test_the_way_back_is_another_route_in_taipei(bot):
    browser = (await run(bot, "bus route", route="TPE1", stop="0:A4")).view
    switched = await press(bot, browser, "switch")
    assert switched.embed.title == "307莒光往板橋前站"
    assert "**西門**" in switched.embed.description  # The same place, under its ID on that side.
    assert (await press(bot, browser, "related", "TPE3")).embed.title == "307西藏往撫遠街"
    assert part(browser, "switch") is None  # It has no return route.


async def test_the_way_back_is_the_other_direction_elsewhere(world, bot):
    browser = (await run(bot, "bus route", route="TXG300", stop="0:T2")).view
    before = len(world.requests)
    switched = await press(bot, browser, "switch")
    assert switched.embed.title == "300 往 臺中車站" and "**科博館**" in switched.embed.description
    assert len(world.requests) == before


async def test_loops_do_not_repeat_menu_values(bot):
    shown = await run(bot, "bus route", route="TXG307")  # The fakes reject repeated values.
    assert [option.value for option in part(shown.view, "stop").options] == [
        "TXG307|0|1|T1", "TXG307|0|2|T2", "TXG307|0|3|T3", "TXG307|0|4|T1"]


async def test_searching_for_another_route_reuses_the_message(world, bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    form = (await press(bot, browser, "search")).modal
    found = await submit(bot, form, ["300"], ["TXG"])
    assert found.embed.title == "300 往 靜宜大學" and found.sent == []
    form = (await press(bot, browser, "search")).modal
    missing = await submit(bot, form, ["沒有這條"])
    assert missing.embed.title == "300 往 靜宜大學"  # Still there...
    assert "找不到" in missing.sent[0]["content"]  # ...with the reason below it.


async def test_only_the_person_who_asked_can_press(bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    stranger = await press(bot, browser, "next", user=USER + 1)
    assert stranger.shown == [] and "不是你的查詢" in stranger.sent[0]["content"]


async def test_alerts_are_on_the_route_itself(world, bot):
    world.alerts["TPE1"] = [{"title": "因活動改道", "description": "西門不停靠"}]
    assert (await run(bot, "bus route", route="TPE1")).embed.description.startswith("⚠️ 因活動改道")


# --- one stop of a route -------------------------------------------------------------------


async def open_card(bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    return (await press(bot, browser, "stop", "TPE1|0|4|A4")).sent[0]["view"]


async def test_a_card_leads_to_the_route_the_stop_and_bikes(bot):
    card = await open_card(bot)
    route = await press(bot, card, "route")
    assert route.deferred == {"ephemeral": True, "thinking": True} and "**西門**" in route.embed.description
    board = await press(bot, card, "board")
    assert board.embed.title == "🚏 西門｜台北市" and board.deferred["ephemeral"]
    bikes = await press(bot, card, "bikes")
    assert bikes.embed.title == "西門 附近的 YouBike" and "80 公尺" in bikes.embed.fields[0].value


async def test_reminders_are_set_up_from_a_card(world, bot):
    card = await open_card(bot)
    form = (await press(bot, card, "remind")).modal
    done = await submit(bot, form, ["7", "07：30 - 0900"], ["weekdays", "both"])
    assert "已建立提醒：307莒光往撫遠街・西門・到站前 7 分鐘・平日 07:30–09:00" in done.sent[0]["content"]
    assert world.reminders[0]["stopid"] == "A4" and world.reminders[0]["channels"] == ["discord", "app"]
    form = (await press(bot, card, "remind")).modal
    await submit(bot, form, ["5", ""])  # As offered: once, within the hour, by Discord.
    assert world.reminders[1]["schedule"]["type"] == "once" and world.reminders[1]["channels"] == ["discord"]


@pytest.mark.parametrize(("texts", "choices", "expected"), [
    (["0", ""], ["once:60", "app"], "1 到 30"),
    (["五", ""], ["once:60", "app"], "1 到 30"),
    (["5", ""], ["daily", "app"], "開始與結束時間"),
    (["5", "7-9"], ["daily", "app"], "HH:MM"),
])
async def test_mistakes_in_the_form_are_explained(world, bot, texts, choices, expected):
    form = (await press(bot, await open_card(bot), "remind")).modal
    wrong = await submit(bot, form, texts, choices)
    assert expected in wrong.sent[0]["content"] and world.reminders == []


async def test_without_an_account_the_form_is_not_even_opened(world, bot):
    card = await open_card(bot)
    world.linked = False
    refused = await press(bot, card, "remind")
    assert refused.modal is None and "還沒有連結" in refused.sent[0]["content"]
    link = await press(bot, refused.sent[0]["view"], "link")  # The remedy is right there.
    assert link.sent[0]["embed"].title == "連結 YABus 帳號"
    assert link.sent[0]["view"].children[0].url.startswith("https://busapp.test/")


async def test_trips_start_from_a_card_after_choosing_where_to_get_off(monkeypatch, world, bot):
    card = await open_card(bot)
    from tests import fakes

    seen = []

    class Seen(FakeInteraction):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            seen.append(self)

    monkeypatch.setattr(fakes, "FakeInteraction", Seen)
    pressed = asyncio.create_task(press(bot, card, "track"))
    while not (seen and seen[0].shown):
        await asyncio.sleep(0.01)
    question = seen[0]
    options = part(question.view, "choice").options
    assert options[0].label == "5. 臺北車站"  # Only stops ahead.
    await press(bot, question.view, "choice", "A5")
    result = await pressed
    assert world.trips == [{"device_id": "7", "routeid": "TPE1", "pathid": 0, "board_stopid": "A4", "dest_stopid": "A5"}]
    assert result.embed.title == "乘車追蹤：307莒光往撫遠街"


async def test_a_stop_is_the_one_that_was_listed_even_after_a_switch(bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    listed = part(browser, "stop").options[3].value
    await press(bot, browser, "switch")  # The menu may still be open on another device.
    picked = await press(bot, browser, "stop", listed)
    assert picked.sent[0]["embed"].title == "西門（307莒光往撫遠街）"
    assert browser.route.routeid == "TPE2" and browser.stopid is None


async def test_a_loop_is_ridden_forwards(bot):
    card = await open_stop(Rider(bot, USER, "zh-TW"), "TXG307", 0, "T2", dest_stopid="T1")
    assert "到 **臺中車站**：2 站" in card.render()["embed"].description


# --- /bus stop and /bus between --------------------------------------------------------------


async def test_a_stop_board_lists_every_route_soonest_first(world, bot):
    shown = await run(bot, "bus stop", name="TPE:西門")
    assert shown.embed.title == "🚏 西門｜台北市" and "4 個路線方向" in shown.embed.footer.text
    lines = shown.embed.description.splitlines()
    assert "**307西藏往撫遠街**" in lines[0] or "**9** 往 西門" in lines[0]
    chosen = next(option for option in part(shown.view, "call").options if option.value.startswith("TPE2|"))
    opened = await press(bot, shown.view, "call", chosen.value)
    assert opened.sent[0]["embed"].title == "西門（307莒光往板橋前站）"


async def test_a_reordered_board_still_opens_the_route_that_was_picked(world, bot):
    shown = await run(bot, "bus stop", name="TPE:西門")
    old = {option.label: option.value for option in part(shown.view, "call").options}
    shown.view.data.calls.reverse()  # A live update while the menu is open.
    opened = await press(bot, shown.view, "call", old["307莒光往撫遠街"])
    assert opened.sent[0]["embed"].title == "西門（307莒光往撫遠街）"


async def test_big_boards_can_be_filtered(world, bot):
    for number in range(30):
        world.routes[f"TPE9{number}"] = {**world.routes["TPE3"], "name": f"紅{number}"}
    board = (await run(bot, "bus stop", name="TPE:西門")).view
    assert part(board, "next") is not None
    filtered = await submit(bot, (await press(bot, board, "filter")).modal, ["莒光"])
    assert len(filtered.embed.description.splitlines()) == 2 and "篩選：莒光" in filtered.embed.footer.text
    cleared = await submit(bot, (await press(bot, board, "filter")).modal, [""])
    assert "34 個路線方向" in cleared.embed.footer.text


async def test_direct_routes_and_the_trip_home(bot):
    shown = await run(bot, "bus between", origin="TPE:板橋前站", dest="TPE:西門")
    assert shown.embed.title == "板橋前站 → 西門｜台北市"
    assert "**307西藏往撫遠街** ・ 1 站，約 1 分" in shown.embed.description
    card = await press(bot, shown.view, "call", part(shown.view, "call").options[0].value)
    assert "到 **西門**" in card.sent[0]["embed"].description
    home = await press(bot, shown.view, "swap")
    assert home.embed.title == "西門 → 板橋前站｜台北市" and "307莒光往板橋前站" in home.embed.description


async def test_no_direct_route_names_the_city_that_was_searched(bot):
    shown = await run(bot, "bus between", origin="台北 西門", dest="科博館")
    assert shown.sent[0]["content"].startswith("在台北市和鄰近縣市找不到從「西門」直達「科博館」的公車。")
    # Names are repeated the way they were typed.
    assert "直達「臺中車站」" in (await run(bot, "bus between", origin="TPE:西門", dest="臺中車站")).sent[0]["content"]


async def test_direct_routes_ask_for_the_city_when_nothing_tells(monkeypatch, bot):
    waiting = Waiting(monkeypatch, bot, "bus between", origin="板橋前站", dest="西門")
    await answer(waiting, bot, "NWT")
    assert (await waiting.task).embed.title == "板橋前站 → 西門｜新北市"


# --- timetable -----------------------------------------------------------------------------


async def test_a_timetable_shows_the_day_the_operator_and_alerts(world, bot):
    every_day = dict.fromkeys(("mon", "tue", "wed", "thu", "fri", "sat", "sun"), 1)
    world.schedules["TXG300"] = [
        {"direction": 0, "kind": "timetable", "service_days": every_day, "payload": {"stop_times": [{"departure": "00:00"}]}},
        {"direction": 0, "kind": "timetable", "service_days": every_day, "payload": {"stop_times": [{"departure": "23:59"}]}},
    ]
    world.alerts["TXG300"] = [{"title": "改道", "description": "科博館不停靠"}]
    shown = await run(bot, "bus schedule", route="台中 300")
    text = shown.embed.description
    assert "下一班 **23:59**" in text and "從 臺中車站 發車" in text and "`23`　59" in text
    assert [field.name for field in shown.embed.fields] == ["⚠️ 改道", "客運業者"]
    days = part(shown.view, "day").options
    assert len(days) == 7 and days[0].default
    tomorrow = await press(bot, shown.view, "day", days[1].value)
    assert "下一班" not in tomorrow.embed.description and part(shown.view, "day").options[1].default
    assert "沒有時刻表資料" in (await press(bot, shown.view, "switch")).embed.description


# --- the account ---------------------------------------------------------------------------


async def test_favorites_open_what_they_stand_for(world, bot):
    world.favorites = {"groups": {
        "通勤": [
            {"type": "boarding", "routeId": "TPE1", "routeName": "307", "pathId": 0, "rawStopId": "A4", "stopName": "西門",
             "destinationStopName": "撫遠街"},
            {"type": "route", "routeId": "TXG300", "routeName": "300"},
        ],
        "家": [{"type": "station", "provider": "tpe", "stationId": "1", "stationName": "西門"},
               {"type": "boarding", "routeId": "TPE1", "routeName": "307", "pathId": 0, "rawStopId": "gone", "stopName": "舊站"}],
    }}
    shown = await run(bot, "bus favorites")
    assert shown.deferred["ephemeral"]
    text = shown.embed.description
    assert "### 通勤" in text and "**307** 西門 → 撫遠街" in text and "🚏 西門" in text
    titles = [(await press(bot, shown.view, "favorite", option.value)).sent[0]["embed"].title
              for option in part(shown.view, "favorite").options]
    assert titles == ["西門（307莒光往撫遠街）", "300 往 靜宜大學", "🚏 西門｜台北市", "307莒光往撫遠街"]


async def test_a_favorite_is_the_one_that_was_listed_even_if_they_change(world, bot):
    station = {"type": "station", "provider": "tpe", "stationId": "1", "stationName": "西門"}
    route = {"type": "route", "routeId": "TXG300", "routeName": "300"}
    world.favorites = {"groups": {"通勤": [station, route], "週末": [route]}}
    board = (await run(bot, "bus favorites")).view
    listed = {option.label: option.value for option in part(board, "favorite").options}
    assert list(listed) == ["西門", "300"]  # Once each, however many groups it is in.
    world.favorites = {"groups": {"通勤": [route]}}
    await board.load(force=True)  # A live update, not on screen yet.
    assert (await press(bot, board, "favorite", listed["300"])).sent[0]["embed"].title == "300 往 靜宜大學"
    assert (await press(bot, board, "favorite", listed["西門"])).sent[0]["embed"].title == "🚏 西門｜台北市"


async def test_no_favorites_yet(bot):
    shown = await run(bot, "bus favorites")
    assert "收藏是空的" in shown.embed.description and shown.view.children == []


async def test_reminders_are_managed_from_their_list(world, bot):
    world.reminders = [
        world.reminder("rem_1", {"routeid": "TPE1", "pathid": 0, "stopid": "A4", "threshold_minutes": 5, "channels": ["app"],
                                 "schedule": {"weekdays": [1, 3], "start": "07:30", "end": "09:00"}}),
        world.reminder("rem_2", {"routeid": "TXG300", "pathid": 0, "stopid": "T3", "threshold_minutes": 9,
                                 "channels": ["discord"], "schedule": {"once_minutes": 60}}),
    ]
    manager = (await run(bot, "remind list")).view
    assert all(part(manager, name).disabled for name in ("toggle", "edit", "delete"))  # Nothing picked yet.
    assert "<t:" not in "".join(option.description for option in part(manager, "reminder").options)

    await press(bot, manager, "reminder", "rem_1")
    paused = await press(bot, manager, "toggle")
    assert world.reminders[0]["enabled"] is False and "已暫停" in paused.embed.description
    assert part(manager, "toggle").label == "恢復"

    form = (await press(bot, manager, "edit")).modal
    # Days only the app offers are kept unless something else is picked.
    changed = await submit(bot, form, ["10", "07:30-09:00"])
    assert world.reminders[0]["threshold_minutes"] == 10 and world.reminders[0]["schedule"]["weekdays"] == [1, 3]
    assert "到站前 10 分鐘・週一、三 07:30–09:00" in changed.embed.description
    form = (await press(bot, manager, "edit")).modal
    await submit(bot, form, ["10", "18:00-19:00"], ["weekends", "discord"])
    assert world.reminders[0]["schedule"] == {"type": "weekly", "weekdays": [6, 7], "start": "18:00", "end": "19:00"}

    await press(bot, manager, "delete")
    assert [item["reminder_id"] for item in world.reminders] == ["rem_2"]


async def test_a_reminder_form_changes_the_reminder_it_was_opened_for(world, bot):
    world.reminders = [
        world.reminder(name, {"routeid": "TPE1", "pathid": 0, "stopid": stop, "threshold_minutes": 5, "channels": ["app"],
                              "schedule": {"weekdays": [1], "start": "07:30", "end": "09:00"}})
        for name, stop in (("rem_1", "A4"), ("rem_2", "A5"))
    ]
    manager = (await run(bot, "remind list")).view
    await press(bot, manager, "reminder", "rem_1")
    form = (await press(bot, manager, "edit")).modal
    await press(bot, manager, "reminder", "rem_2")  # In Discord on another device, say.
    await submit(bot, form, ["10", "07:30-09:00"])
    assert [item["threshold_minutes"] for item in world.reminders] == [10, 5] and manager.chosen == "rem_2"
    manager.chosen = None  # Deleted there, while the buttons here still work.
    for button in ("toggle", "edit", "delete"):
        part(manager, button).disabled = False
        assert (await press(bot, manager, button)).embed.title == "我的到站提醒"
    assert len(world.reminders) == 2 and all(item["enabled"] for item in world.reminders)


async def test_remind_add_understands_plain_text(world, bot):
    done = await run(bot, "remind add", route="台中 300", stop="1:U2", when="daily", start="0730", end="9:00")
    assert world.reminders[0]["stop_name"] == "科博館" and world.reminders[0]["schedule"]["start"] == "07:30"
    assert "300 往 臺中車站・科博館" in done.screen["content"]
    assert "HH:MM" in (await run(bot, "remind add", route="TPE1", stop="0:A1", when="daily", start="7", end="9")).sent[0]["content"]


async def test_track_understands_plain_text(world, bot):
    await run(bot, "track", route="307莒光往撫遠街", board="西門", dest="臺北車站")
    assert world.trips == [{"device_id": "7", "routeid": "TPE1", "pathid": 0, "board_stopid": "A4", "dest_stopid": "A5"}]
    backwards = await run(bot, "track", route="TPE1", board="0:A4", dest="1:B1")
    assert "下車站必須在上車站之後" in backwards.sent[0]["content"]


async def test_a_trip_can_be_cancelled(bot):
    shown = await run(bot, "track", route="TPE1", board="0:A1", dest="0:A4")
    assert "tr_1" in bot.trip_registry
    cancelled = await press(bot, shown.view, "cancel")
    assert "已取消" in cancelled.embed.fields[0].value and part(cancelled.view, "cancel") is None
    assert "tr_1" not in bot.trip_registry


# --- menu, YouBike and help --------------------------------------------------------------------


async def test_the_menu_leads_everywhere_and_stays(world, bot):
    menu = (await run(bot, "bus menu")).view
    assert part(menu, "familiar") is None and part(menu, "forget") is None  # Nothing to offer yet.
    route = await submit(bot, (await press(bot, menu, "route")).modal, ["300"])
    assert route.deferred == {"ephemeral": True, "thinking": True} and route.embed.title == "300 往 靜宜大學"
    stop = await submit(bot, (await press(bot, menu, "stop")).modal, ["西門"], ["TPE"])
    assert stop.embed.title == "🚏 西門｜台北市"
    between = await submit(bot, (await press(bot, menu, "between")).modal, ["板橋前站", "西門"], ["TPE"])
    assert between.embed.title == "板橋前站 → 西門｜台北市"
    bikes = await submit(bot, (await press(bot, menu, "bikes")).modal, ["西門"], ["TPE"])
    assert "捷運西門站" in bikes.embed.fields[0].name
    assert (await press(bot, menu, "favorites")).embed.title == "我的收藏"
    assert (await press(bot, menu, "reminders")).embed.title == "我的到站提醒"


async def test_the_menu_remembers_until_told_to_forget(bot):
    await run(bot, "bus route", route="TXG300")
    await run(bot, "bus stop", name="TPE:西門")
    menu = (await run(bot, "bus menu")).view
    assert [option.value for option in part(menu, "familiar").options] == ["TXG300", "TPE:西門"]
    assert (await press(bot, menu, "familiar", "TXG300")).sent[0]["embed"].title == "300 往 靜宜大學"
    assert (await press(bot, menu, "familiar", "TPE:西門")).sent[0]["embed"].title == "🚏 西門｜台北市"
    await press(bot, menu, "forget")
    assert part(menu, "familiar") is None and bot.recent.routes(USER) == [] and bot.recent.regions(USER) == ()


async def test_without_a_service_token_account_buttons_are_left_out(world):
    async with running_bot(world, token="") as bot:
        menu = (await run(bot, "bus menu")).view
        assert part(menu, "favorites") is None and part(menu, "route") is not None
        assert part(await open_card(bot), "remind") is None


async def test_youbike_takes_the_city_from_anywhere(monkeypatch, bot):
    assert "捷運西門站" in (await run(bot, "youbike", query="西門", city="Taipei")).embed.fields[0].name
    assert "捷運西門站" in (await run(bot, "youbike", query="台北 西門")).embed.fields[0].name
    waiting = Waiting(monkeypatch, bot, "youbike", query="西門")
    await answer(waiting, bot, "Taipei")
    assert "可借 **5**" in (await waiting.task).embed.fields[0].value
    assert "找不到" in (await run(bot, "youbike", query="台北 沒有這站")).sent[0]["content"]


async def test_help_lists_every_command_by_its_localised_name(bot):
    fields = "\n".join(field.value for field in (await run(bot, "yabus help")).sent[0]["embed"].fields)
    for name in ("/公車 路線", "/公車 直達", "/提醒 新增", "/乘車追蹤", "/youbike", "/yabus 連結"):
        assert f"`{name}`" in fields
    english = "\n".join(f.value for f in (await run(bot, "yabus help", locale="en-US")).sent[0]["embed"].fields)
    assert "`/bus between`　Direct buses from one stop to another" in english


async def test_english_screens_have_no_leftover_chinese_labels(bot):
    shown = await run(bot, "bus route", route="TXG300", locale="en-US")
    assert shown.embed.title == "300 to Providence University"
    assert [item.label for item in shown.view.children if getattr(item, "label", None)] == [
        "Switch direction", "Refresh", "Auto-update", "Timetable", "Another route", "Open in YABus"]


# --- realtime ---------------------------------------------------------------------------------


async def test_refresh_fetches_again_and_old_data_is_never_paged_through(world, bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    world.eta = 900
    paged = await press(bot, browser, "next")
    assert paged.deferred is None  # Fresh enough: answered at once.
    refreshed = await press(bot, browser, "refresh")
    assert refreshed.deferred is not None and re.search(r"3[45] 分` 第21站", refreshed.embed.description)
    world.eta = 1800
    browser.loaded_at -= LiveView.STALE_AFTER + 1
    turned = await press(bot, browser, "previous")
    assert turned.deferred is not None and re.search(r"(30|29) 分` 板橋前站", turned.embed.description)


async def test_a_failed_refresh_says_so_but_paging_goes_on_with_what_there_is(world, bot):
    browser = (await run(bot, "bus stop", name="TPE:西門")).view
    world.down.add("/stops/search")
    bot.transit.cache._entries.clear()
    browser.loaded_at -= LiveView.STALE_AFTER + 1
    assert "無法連線" in (await press(bot, browser, "refresh")).sent[0]["content"]
    assert (await press(bot, browser, "call", part(browser, "call").options[0].value)).sent


async def test_live_updates_redraw_and_stop_on_request(monkeypatch, world, bot):
    monkeypatch.setattr(LiveView, "LIVE_EVERY", 0.02)
    browser = (await run(bot, "bus route", route="TPE1")).view
    started = await press(bot, browser, "live")
    assert part(browser, "live").label == "自動更新中" and bot.live_views[USER] is browser
    world.eta = 1200
    bot.transit.REALTIME_TTL = 0
    await asyncio.sleep(0.15)
    assert len(started.shown) > 2 and "20 分" in started.embed.description
    stopped = await press(bot, browser, "live")
    await asyncio.sleep(0.05)
    assert part(browser, "live").label == "自動更新" and bot.live_views == {}
    drawn = len(stopped.shown)
    assert drawn == 1  # Once, to put the button back.
    await asyncio.sleep(0.05)
    assert len(stopped.shown) == drawn


async def test_only_one_live_view_per_person(monkeypatch, bot):
    monkeypatch.setattr(LiveView, "LIVE_EVERY", 0.02)
    first = (await run(bot, "bus route", route="TPE1")).view
    second = (await run(bot, "bus route", route="TXG300")).view
    await press(bot, first, "live")
    await press(bot, second, "live")
    await asyncio.sleep(0.05)
    assert not first.is_live and second.is_live and bot.live_views == {USER: second}


async def test_a_late_update_does_not_take_the_rider_back(monkeypatch, bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    board = (await run(bot, "bus stop", name="TPE:西門")).view
    direct = (await run(bot, "bus between", origin="TPE:板橋前站", dest="TPE:西門")).view
    arrived = asyncio.Event()

    def slowly(lookup):
        async def wait(*args, **kwargs):
            found = await lookup(*args, **kwargs)
            await arrived.wait()
            return found
        return wait

    with monkeypatch.context() as held_up:
        for name in ("load_route", "stop_board", "direct"):
            held_up.setattr(TransitData, name, slowly(getattr(TransitData, name)))
        updates = [asyncio.create_task(view.load(force=True)) for view in (browser, board, direct)]
        await asyncio.sleep(0.05)
    await press(bot, browser, "switch")
    await submit(bot, (await press(bot, board, "search")).modal, ["台中 科博館"])
    await press(bot, direct, "swap")
    assert not any(update.done() for update in updates)
    arrived.set()
    await asyncio.gather(*updates)
    assert browser.route.routeid == "TPE2" and board.data.place.value == "TXG:科博館"
    assert direct.title().startswith("西門 → 板橋前站") and [call.routeid for call in direct.data.calls] == ["TPE2"]


async def test_swapping_twice_at_once_swaps_once(bot):
    direct = (await run(bot, "bus between", origin="TPE:板橋前站", dest="TPE:西門")).view
    await asyncio.gather(press(bot, direct, "swap"), press(bot, direct, "swap"))
    assert (direct.origin, direct.dest) == ("TPE:西門", "TPE:板橋前站")
    assert [call.routeid for call in direct.data.calls] == ["TPE2"]


async def test_a_live_view_leaves_the_message_to_a_question(monkeypatch, bot):
    monkeypatch.setattr(LiveView, "LIVE_EVERY", 0.02)
    browser = (await run(bot, "bus route", route="TPE1")).view
    started = await press(bot, browser, "live")
    browser.step_aside()
    drawn = len(started.shown)
    await asyncio.sleep(0.08)
    assert len(started.shown) == drawn and not browser.is_live


async def test_buttons_go_dead_while_their_message_can_still_be_edited(monkeypatch, bot):
    monkeypatch.setattr(LiveView, "LIVE_EVERY", 0.02)
    monkeypatch.setattr(LiveView, "LIVE_FOR", 0.05)
    browser = (await run(bot, "bus route", route="TPE1")).view
    await press(bot, browser, "live")
    browser._editable_until = time.monotonic() + 100
    await asyncio.sleep(0.15)
    assert not browser.is_live and browser.timeout <= 100
    await press(bot, browser, "next")
    assert browser.timeout == 600
    await browser.on_timeout()
    assert all(item.disabled for item in browser.children if getattr(item, "url", None) is None)


async def test_a_press_during_a_redraw_still_reaches_its_button(bot):
    browser = (await run(bot, "bus route", route="TPE1")).view
    before = {item.custom_id: item for item in browser.children if getattr(item, "url", None) is None}
    browser.render()
    after = {item.custom_id: item for item in browser.children if getattr(item, "url", None) is None}
    # discord.py looks a press up by custom ID and drops it if the item left its view.
    assert before == after and all(item.view is browser for item in before.values())
