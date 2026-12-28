import discord
import pytest

from yabus_bot.busapi import BusAPIError, EventBatch
from yabus_bot.events import (
    DeliveryError,
    EventDispatcher,
    EventPoller,
    TripInteractionRegistry,
    UserLanguages,
    classify_discord_error,
)

USER = 111111111111111111


class FakeSink:
    def __init__(self, *, dm_error=None, edit_error=None):
        self.dms = []
        self.edits = []
        self.dm_error = dm_error
        self.edit_error = edit_error

    async def dm(self, user_id, *, embed, view):
        if self.dm_error:
            raise self.dm_error
        self.dms.append((user_id, embed, view))

    async def edit_interaction(self, interaction, *, embed, view):
        if self.edit_error:
            raise self.edit_error
        self.edits.append((interaction, embed, view))


class FakeAPI:
    def __init__(self, batches):
        self.batches = list(batches)
        self.acks = []

    async def lease_events(self, *, wait):
        item = self.batches.pop(0)
        if isinstance(item, Exception):
            raise item
        return EventBatch(events=item, lease_seconds=60)

    async def ack_events(self, *, delivered, failed):
        self.acks.append((delivered, failed))
        return {"ok": True}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def trip_event(event_id, status, request_id="tr_1"):
    return {
        "id": event_id,
        "kind": "trip_request_status",
        "discord_user_id": str(USER),
        "payload": {
            "request_id": request_id, "status": status, "route_name": "307", "path_name": "撫遠街",
            "board_stop": {"name": "板橋前站"}, "dest_stop": {"name": "西門"}, "device_name": "Pixel",
            "app_link": "/route/tpe/355841368?routeId=TPE307",
        },
    }


def reminder_event(event_id):
    return {
        "id": event_id,
        "kind": "arrival_reminder",
        "discord_user_id": str(USER),
        "payload": {"route_name": "307", "stop_name": "西門", "path_name": "撫遠街", "eta_seconds": 240,
                    "app_link": "/route/tpe/355841368?routeId=TPE307&stopId=1003"},
    }


def dispatcher(sink, registry=None, languages=None):
    return EventDispatcher(sink, registry or TripInteractionRegistry(), languages or UserLanguages(),
                           app_base="https://busapp.example")


async def test_reminder_is_sent_by_dm_with_an_app_link_and_acked():
    sink = FakeSink()
    languages = UserLanguages()
    languages.record(USER, "en")
    api = FakeAPI([[reminder_event(1)]])
    result = await EventPoller(api, dispatcher(sink, languages=languages)).run_once()
    assert result == {"delivered": 1, "failed": 0}
    assert api.acks == [([1], [])]
    user_id, embed, view = sink.dms[0]
    assert user_id == USER and "almost at" in embed.title
    assert view.children[0].url == "https://busapp.example/route/tpe/355841368?routeId=TPE307&stopId=1003"


async def test_a_reminder_says_when_the_bus_is_due_not_how_soon():
    sink = FakeSink()
    event = reminder_event(1)
    event["payload"] |= {"routeid": "TPE307", "pathid": 0, "stopid": "1003", "fired_at": 1000}
    await dispatcher(sink).deliver(event)
    _, embed, view = sink.dms[0]
    assert embed.description == "307 往 撫遠街\n預計 <t:1240:t>（<t:1240:R>）到站。"
    # A button that needs nothing remembered, so it survives a restart.
    assert view.children[1].custom_id == "stop:TPE307:0:1003" and view.timeout is None


async def test_failures_name_the_attempt_they_belong_to():
    """BusAPI ignores a failure of an attempt it has moved on from."""
    sink = FakeSink(dm_error=DeliveryError("discord 500", permanent=False))
    api = FakeAPI([[{**reminder_event(5), "attempt": 3}]])
    await EventPoller(api, dispatcher(sink)).run_once()
    assert api.acks == [([], [{"id": 5, "error": "discord 500", "permanent": False, "attempt": 3}])]


async def test_closed_dms_are_reported_as_permanent_failures():
    sink = FakeSink(dm_error=DeliveryError("discord 50278: no mutual guilds", permanent=True))
    api = FakeAPI([[reminder_event(5)]])
    await EventPoller(api, dispatcher(sink)).run_once()
    assert api.acks == [([], [{"id": 5, "error": "discord 50278: no mutual guilds", "permanent": True}])]


async def test_trip_progress_edits_the_track_response_then_falls_back_to_dm():
    clock = Clock()
    registry = TripInteractionRegistry(clock=clock)
    interaction = object()
    registry.remember("tr_1", interaction, "zh-TW")
    sink = FakeSink()
    d = dispatcher(sink, registry)

    await d.deliver(trip_event(1, "delivered"))
    assert len(sink.edits) == 1 and sink.edits[0][0] is interaction
    assert sink.edits[0][2] is discord.utils.MISSING  # keep the Cancel button
    assert "請在 YABus 確認" in sink.edits[0][1].fields[0].value

    # After the interaction token window, progress is dropped and outcomes go by DM.
    clock.now += 14 * 60 + 1
    await d.deliver(trip_event(2, "opened"))
    assert sink.dms == [] and len(sink.edits) == 1
    await d.deliver(trip_event(3, "started"))
    assert len(sink.dms) == 1 and "開始乘車追蹤" in sink.dms[0][1].fields[0].value


async def test_terminal_status_drops_controls_and_failed_edit_uses_dm():
    registry = TripInteractionRegistry()
    registry.remember("tr_1", object(), "zh-TW")
    sink = FakeSink()
    await dispatcher(sink, registry).deliver(trip_event(1, "failed"))
    assert sink.edits[0][2].children[0].label == "在 YABus 開啟"
    assert registry.get("tr_1") is None

    registry.remember("tr_2", object(), "zh-TW")
    sink = FakeSink(edit_error=DeliveryError("discord 404", permanent=True))
    await dispatcher(sink, registry).deliver(trip_event(2, "expired", request_id="tr_2"))
    assert len(sink.dms) == 1


async def test_user_initiated_outcomes_are_not_dmed():
    sink = FakeSink()
    for status in ("cancelled", "superseded", "pending"):
        await dispatcher(sink).deliver(trip_event(1, status))
    assert sink.dms == [] and sink.edits == []


async def test_unknown_kinds_are_acked_and_crashes_retry():
    class Exploding(FakeSink):
        async def dm(self, user_id, *, embed, view):
            raise RuntimeError("bug")

    api = FakeAPI([[{"id": 1, "kind": "future_kind", "discord_user_id": str(USER), "payload": {}}, reminder_event(2)]])
    await EventPoller(api, dispatcher(Exploding())).run_once()
    assert api.acks == [([1], [{"id": 2, "error": "bot error: RuntimeError", "permanent": False}])]


async def test_poller_backs_off_when_busapi_is_down():
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise KeyboardInterrupt  # escape run_forever

    down = BusAPIError(503, "primary_unavailable", "down")
    api = FakeAPI([down, down, down])
    with pytest.raises(KeyboardInterrupt):
        await EventPoller(api, dispatcher(FakeSink()), sleep=fake_sleep).run_forever()
    assert sleeps == [2.0, 4.0, 8.0]


class _Response:
    def __init__(self, status):
        self.status = status
        self.reason = "x"


def test_discord_error_classification():
    forbidden = discord.Forbidden(_Response(403), {"code": 50007, "message": "Cannot send messages to this user"})
    assert classify_discord_error(forbidden).permanent
    server = discord.HTTPException(_Response(503), {"code": 0, "message": "unavailable"})
    assert not classify_discord_error(server).permanent
