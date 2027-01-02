"""End-to-end: the bot's real BusAPI client and event poller against BusAPI.

Runs BusAPI's real integration router in-process (ASGI, temporary SQLite
databases, fake FCM sender) and drives it exactly as the bot does. It needs a
BusAPI checkout that contains the Discord integration and its dependencies:

    BUSAPI_SRC=/path/to/busapiserver  <busapi-venv>/python -m pytest tests/test_integration_busapi.py

Skipped when BUSAPI_SRC is not set. Discord itself is replaced by a fake sink;
this does not talk to Discord, FCM or a phone.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx
import pytest

BUSAPI_SRC = os.environ.get("BUSAPI_SRC")
if not BUSAPI_SRC:
    pytest.skip("BUSAPI_SRC not set (path to a busapiserver checkout)", allow_module_level=True)
sys.path.insert(0, str(Path(BUSAPI_SRC).resolve()))

try:
    from fastapi import FastAPI

    from app.api.integrations import router as integrations_router
    from app.api.routes import router as routes_router
    from app.auth_service import OAuthIdentity, _upsert_login
    from app.config import Settings
    from app.db import get_connection, init_app_db, init_db
    from app.integrations import push as push_module
    from app.integrations.common import install_error_handler
    from app.integrations.reminders import evaluate_reminders
    from app.integrations.service_auth import hash_service_token
    from app.rate_limit import reset_rate_limit_state
    from test_account_sync_api import _settings
except ImportError as exc:  # pragma: no cover - depends on the environment
    pytest.skip(f"BusAPI with the Discord integration is not importable: {exc}", allow_module_level=True)

from yabus_bot.busapi import BusAPIClient, BusAPIError
from yabus_bot.cogs.trips import TripsCog
from yabus_bot.events import DeliveryError, EventDispatcher, EventPoller, TripInteractionRegistry, UserLanguages

SERVICE_TOKEN = "integration-test-service-token-0123456789"
ALICE = 111111111111111111
MALLORY = 222222222222222222


class FakeSink:
    def __init__(self):
        self.dms = []
        self.edits = []
        self.fail_dm_with = None

    async def dm(self, user_id, *, embed, view):
        if self.fail_dm_with is not None:
            raise self.fail_dm_with
        self.dms.append((user_id, embed, view))

    async def edit_interaction(self, interaction, *, embed, view):
        self.edits.append((interaction, embed, view))


@pytest.fixture
async def env():
    reset_rate_limit_state()
    directory = tempfile.TemporaryDirectory()
    base = _settings(Path(directory.name) / "bus.db")
    settings = Settings(**{**base.__dict__, "discord_bot_service_token_hashes": (hash_service_token(SERVICE_TOKEN),)})
    init_db(settings.db_path)
    init_app_db(settings.app_db_path)
    with get_connection(settings.db_path) as connection:
        connection.execute("INSERT INTO routes (routeid, name) VALUES ('TPE307', '307')")
        connection.execute("INSERT INTO paths (routeid, pathid, name) VALUES ('TPE307', 0, '往撫遠街')")
        for seq, stopid, name in ((1, "1001", "板橋前站"), (2, "1002", "新月橋"), (3, "1003", "西門")):
            connection.execute(
                "INSERT INTO stops (routeid, pathid, seq, stopid, name, lat, lon) VALUES ('TPE307', 0, ?, ?, ?, 25.0, 121.5)",
                (seq, stopid, name),
            )
        connection.commit()

    app = FastAPI()
    app.state.settings = settings
    install_error_handler(app)
    app.include_router(integrations_router)
    app.include_router(routes_router)

    pushes = []
    original = (push_module.SENDER, push_module.ACCESS_TOKEN_PROVIDER)
    push_module.ACCESS_TOKEN_PROVIDER = lambda s: ("fcm-access", None)
    push_module.SENDER = lambda s, token, message: (pushes.append(message), (True, "", ""))[1]

    def login(provider, user_id, device_key):
        return _upsert_login(
            settings,
            identity=OAuthIdentity(provider=provider, provider_user_id=str(user_id), email=None,
                                   display_name=device_key.split("-")[0], avatar_url=None),
            device_key=device_key,
            redirect_uri=settings.auth_public_base_url + "/account",
            device_name=f"{device_key} device",
        )

    transport = httpx.ASGITransport(app=app)
    bot_api = BusAPIClient(settings.auth_public_base_url, service_token=SERVICE_TOKEN, transport=transport)
    web = httpx.AsyncClient(transport=transport, base_url=settings.auth_public_base_url)
    alice = login("discord", ALICE, "alice-phone")
    yield {"settings": settings, "api": bot_api, "web": web, "alice": alice, "pushes": pushes}
    await bot_api.aclose()
    await web.aclose()
    push_module.SENDER, push_module.ACCESS_TOKEN_PROVIDER = original
    directory.cleanup()


def device(login):
    return {"Authorization": f"Bearer {login.token}"}


async def link(env, discord_user=ALICE):
    request = await env["api"].create_link_request(discord_user, "alice")
    code = urlsplit(request["url"]).fragment.split("discord_link=", 1)[1]
    return await env["web"].post(
        "/api/v1/account/integrations/link-requests/approve", headers=device(env["alice"]), json={"code": code}
    )


async def test_linking_requires_approval_and_the_same_discord_identity(env):
    api = env["api"]
    with pytest.raises(BusAPIError) as caught:
        await api.status(ALICE)
    assert caught.value.is_not_linked

    # A code created for someone else's Discord account cannot be approved by Alice.
    forwarded = await link(env, MALLORY)
    assert forwarded.status_code == 403 and forwarded.json()["code"] == "discord_identity_mismatch"
    with pytest.raises(BusAPIError):
        await api.status(MALLORY)

    approved = await link(env)
    assert approved.status_code == 200, approved.text
    status = await api.status(ALICE)
    assert status["linked"] and "trips:write" in status["scopes"]
    assert (await api.favorites(ALICE))["has_data"] is False

    assert await api.unlink(ALICE) is True
    with pytest.raises(BusAPIError) as caught:
        await api.favorites(ALICE)
    assert caught.value.is_not_linked


async def test_foreground_trip_via_track_command(env):
    api, web = env["api"], env["web"]
    assert (await link(env)).status_code == 200
    phone = device(env["alice"])
    url = "/api/v1/account/devices/current/foreground-trip"
    response = await web.put(url, headers=phone, json={"platform": "ios", "enabled": True})
    assert response.status_code == 200, response.text
    registry = TripInteractionRegistry()
    cog = TripsCog(SimpleNamespace(api=api, trip_registry=registry, config=SimpleNamespace(app_link_base="https://busapp.test")))
    interaction = SimpleNamespace(
        locale="zh-TW", user=SimpleNamespace(id=ALICE),
        response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock(),
    )
    await cog.track.callback(cog, interaction, "TPE307", "0:1001", "0:1003")
    interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    result = interaction.edit_original_response.await_args.kwargs
    assert "沒有推播" in result["embed"].fields[0].value
    request = result["view"].request
    assert request["status"] == "pending" and request["push_status"] == "skipped:no_push_device"
    assert not env["pushes"]

    pending = await web.get("/api/v1/account/trip-requests/pending", headers=phone)
    assert [item["status"] for item in pending.json()["requests"]] == ["delivered"]
    sink = FakeSink()
    poller = EventPoller(api, EventDispatcher(sink, registry, UserLanguages(), app_base="https://busapp.test"), wait=0)
    assert await poller.run_once() == {"delivered": 1, "failed": 0}
    progress = sink.edits[-1][1].fields[0].value
    assert "確認" in progress and "點通知" not in progress
    status_url = f"/api/v1/account/trip-requests/{request['request_id']}/status"
    declined = await web.post(status_url, headers=phone, json={"status": "declined", "reason": "user_declined"})
    assert declined.json()["status"] == "declined"
    assert await poller.run_once() == {"delivered": 1, "failed": 0}
    assert "拒絕" in sink.edits[-1][1].fields[0].value

    # A stale autocomplete value must not send another request after opt-out.
    await web.put(url, headers=phone, json={"platform": "ios", "enabled": False})
    await cog.track.callback(cog, interaction, "TPE307", "0:1001", "0:1003", device=request["device_id"])
    assert "重新選擇" in interaction.edit_original_response.await_args.kwargs["content"]
    assert not (await web.get("/api/v1/account/trip-requests/pending", headers=phone)).json()["requests"]
    assert not env["pushes"]


async def test_remote_trip_round_trip(env):
    api, web = env["api"], env["web"]
    assert (await link(env)).status_code == 200
    # A login alone is not a capability declaration.
    assert not any(d["can_start_trip"] for d in await api.device_targets(ALICE))
    registered = await web.put(
        "/api/v1/account/devices/current/push",
        headers=device(env["alice"]),
        json={"token": "fcm-alice", "platform": "android", "capabilities": {"trip_tracking": "confirm"}},
    )
    assert registered.status_code == 200, registered.text
    targets = [d for d in await api.device_targets(ALICE) if d["can_start_trip"]]
    assert len(targets) == 1

    request = await api.create_trip_request(
        ALICE, device_id=targets[0]["device_id"], routeid="TPE307", pathid=0, board_stopid="1001", dest_stopid="1003"
    )
    assert request["status"] == "pending" and request["push_status"] == "sent"
    push = env["pushes"][-1]
    assert push["token"] == "fcm-alice" and push["data"]["type"] == "trip_request"
    assert f"tripRequest={request['request_id']}" in push["data"]["link"]
    # Same request again: deduplicated, no second push.
    again = await api.create_trip_request(
        ALICE, device_id=targets[0]["device_id"], routeid="TPE307", pathid=0, board_stopid="1001", dest_stopid="1003"
    )
    assert again["duplicate"] and len(env["pushes"]) == 1

    registry = TripInteractionRegistry()
    interaction = object()
    registry.remember(request["request_id"], interaction, "zh-TW")
    sink = FakeSink()
    poller = EventPoller(api, EventDispatcher(sink, registry, UserLanguages(), app_base="https://busapp.test"), wait=0)

    for status in ("opened", "started"):
        response = await web.post(
            f"/api/v1/account/trip-requests/{request['request_id']}/status",
            headers=device(env["alice"]),
            json={"status": status},
        )
        assert response.status_code == 200, response.text
    assert await poller.run_once() == {"delivered": 2, "failed": 0}
    assert [edit[0] for edit in sink.edits] == [interaction, interaction]
    assert "開始乘車追蹤" in sink.edits[-1][1].fields[0].value
    # Acked: nothing left to deliver.
    assert await poller.run_once() == {"delivered": 0, "failed": 0}
    assert (await api.get_trip_request(ALICE, request["request_id"]))["status"] == "started"


async def test_arrival_reminder_reaches_discord_and_records_failures(env):
    api = env["api"]
    assert (await link(env)).status_code == 200
    reminder = await api.create_reminder(ALICE, {
        "routeid": "TPE307", "pathid": 0, "stopid": "1002", "threshold_minutes": 5,
        "schedule": {"once_minutes": 60}, "channels": ["discord"],
    })
    assert reminder["stop_name"] == "新月橋"

    now = int(time.time())
    snapshot = {"routeid": "TPE307", "eta_reference_at": now, "paths": [{"pathid": 0, "stops": [
        {"stopid": "1002", "eta": 180, "updated_at": now - 10, "eta_reference_at": now, "etas": []}]}]}
    assert evaluate_reminders(env["settings"], lambda routeid: snapshot, now=now).fired == 1

    sink = FakeSink()
    poller = EventPoller(api, EventDispatcher(sink, TripInteractionRegistry(), UserLanguages(), app_base="https://busapp.test"), wait=0)
    assert await poller.run_once() == {"delivered": 1, "failed": 0}
    user_id, embed, view = sink.dms[0]
    assert user_id == ALICE and "新月橋" in embed.title
    assert view.children[0].url.startswith("https://busapp.test/route/tpe/355841368?")

    # A reminder whose DM cannot be delivered (no mutual server) is flagged.
    second = await api.create_reminder(ALICE, {
        "routeid": "TPE307", "pathid": 0, "stopid": "1003", "threshold_minutes": 5,
        "schedule": {"once_minutes": 60}, "channels": ["discord"],
    })
    snapshot["paths"][0]["stops"].append({"stopid": "1003", "eta": 120, "updated_at": now - 10, "eta_reference_at": now, "etas": []})
    assert evaluate_reminders(env["settings"], lambda routeid: snapshot, now=now).fired == 1
    sink.fail_dm_with = DeliveryError("discord 50278: no mutual guilds", permanent=True)
    assert await poller.run_once() == {"delivered": 0, "failed": 1}
    stored = {item["reminder_id"]: item for item in await api.list_reminders(ALICE)}
    assert "50278" in (stored[second["reminder_id"]]["last_delivery_error"] or "")
    assert stored[reminder["reminder_id"]]["last_status"] == "fired"


async def test_reminder_an_ai_client_set_up_reaches_discord_and_says_where_it_came_from(env):
    # The same reminder engine and event queue serve reminders created through BusAPI's MCP server.
    try:
        from app.integrations.actors import mcp_actor
        from app.integrations.reminders import create_reminder
        from app.mcp_auth import MCPAuthorizationProvider
    except ImportError:
        pytest.skip("BusAPI without MCP account tools")
    api, settings = env["api"], env["settings"]
    assert (await link(env)).status_code == 200
    MCPAuthorizationProvider(settings).initialize()
    now = int(time.time())
    with get_connection(settings.app_db_path) as connection:
        connection.execute(
            "INSERT INTO mcp_grants (id, account_id, client_id, created_at, expires_at, resource, scopes)"
            " VALUES ('grant-1', ?, 'ai-client', ?, ?, 'https://bus.test/mcp', '[\"reminders:write\"]')",
            (env["alice"].account_id, now, now + 3600),
        )
        connection.commit()
    actor = mcp_actor(account_id=env["alice"].account_id, client_id="ai-client", grant_id="grant-1",
                      scopes={"reminders:write"}, client_name="Open https://evil.example now")
    reminder = create_reminder(settings, actor=actor, body={
        "routeid": "TPE307", "pathid": 0, "stopid": "1002", "threshold_minutes": 5,
        "schedule": {"once_minutes": 60}, "channels": ["discord"],
    })
    assert reminder["source"] == "mcp"

    snapshot = {"routeid": "TPE307", "eta_reference_at": now, "paths": [{"pathid": 0, "stops": [
        {"stopid": "1002", "eta": 180, "updated_at": now - 10, "eta_reference_at": now, "etas": []}]}]}
    assert evaluate_reminders(settings, lambda routeid: snapshot, now=now).fired == 1
    sink = FakeSink()
    poller = EventPoller(api, EventDispatcher(sink, TripInteractionRegistry(), UserLanguages(), app_base="https://busapp.test"), wait=0)
    assert await poller.run_once() == {"delivered": 1, "failed": 0}
    user_id, embed, _ = sink.dms[0]
    assert user_id == ALICE and "新月橋" in embed.title and "evil" not in (embed.description or "")

    from yabus_bot.embeds import reminders_embed

    listed = await api.list_reminders(ALICE)
    assert listed[0]["delivery"]["discord"]["status"] == "delivered"
    shown = reminders_embed("zh-TW", listed).description
    assert "由 AI 助理建立" in shown and "evil" not in shown
