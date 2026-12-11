import json

import httpx
import pytest

from yabus_bot.busapi import BusAPIClient, BusAPIError

TOKEN = "unit-test-service-token"


def make_client(handler, *, token=TOKEN):
    return BusAPIClient("https://busapi.test", service_token=token, transport=httpx.MockTransport(handler))


async def test_account_calls_carry_service_token_and_acting_user():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"reminders": [{"reminder_id": "rem_1"}]})

    client = make_client(handler)
    assert await client.list_reminders(123456789012345678) == [{"reminder_id": "rem_1"}]
    request = seen[0]
    assert request.url.path == "/api/v1/account/reminders"
    assert request.headers["x-yabus-service-token"] == TOKEN
    assert request.headers["x-yabus-discord-user"] == "123456789012345678"
    assert request.headers["user-agent"].startswith("yabus-discord-bot/")
    await client.aclose()


async def test_public_calls_send_no_credentials():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[{"routeid": "TPE307"}])

    client = make_client(handler)
    await client.search_routes("307")
    assert "x-yabus-service-token" not in seen[0].headers
    assert "x-yabus-discord-user" not in seen[0].headers
    assert seen[0].url.params["query"] == "307"
    await client.aclose()


@pytest.mark.parametrize(
    ("status", "body", "headers", "check"),
    [
        (503, {"detail": "Primary unavailable", "code": "primary_unavailable"}, {}, "is_primary_unavailable"),
        (403, {"detail": "Not linked", "code": "not_linked"}, {}, "is_not_linked"),
        (429, {"detail": "Slow down"}, {"Retry-After": "7"}, "is_rate_limited"),
    ],
)
async def test_error_mapping(status, body, headers, check):
    client = make_client(lambda request: httpx.Response(status, json=body, headers=headers))
    with pytest.raises(BusAPIError) as caught:
        await client.favorites(1)
    assert getattr(caught.value, check)
    if status == 429:
        assert caught.value.retry_after == 7.0 and caught.value.code == "rate_limited"
    await client.aclose()


async def test_conflict_keeps_extra_fields():
    client = make_client(lambda r: httpx.Response(409, json={"detail": "closed", "code": "trip_request_closed", "status": "started"}))
    with pytest.raises(BusAPIError) as caught:
        await client.cancel_trip_request(1, "tr_x")
    assert (caught.value.code, caught.value.extra) == ("trip_request_closed", {"status": "started"})
    await client.aclose()


async def test_network_errors_become_unreachable():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    client = make_client(handler)
    with pytest.raises(BusAPIError) as caught:
        await client.route_stops("TPE307")
    assert caught.value.is_unreachable and caught.value.code == "unreachable"
    await client.aclose()


async def test_account_calls_without_service_token_fail_locally():
    calls = []
    client = make_client(lambda r: calls.append(r) or httpx.Response(200, json={}), token="")
    with pytest.raises(BusAPIError) as caught:
        await client.status(1)
    assert caught.value.code == "service_not_configured" and calls == []
    await client.aclose()


async def test_long_poll_uses_a_longer_timeout_and_acks():
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"events": [{"id": 1, "kind": "x"}], "lease_seconds": 60})
        return httpx.Response(200, json={"ok": True, "delivered": 1, "failed": 0, "retrying": 0})

    client = make_client(handler)
    batch = await client.lease_events(wait=20)
    assert batch.events == [{"id": 1, "kind": "x"}] and batch.lease_seconds == 60
    assert seen[0].extensions["timeout"]["read"] == 35.0
    await client.ack_events(delivered=[1], failed=[{"id": 2, "error": "x", "permanent": True}])
    assert json.loads(seen[1].content) == {"delivered": [1], "failed": [{"id": 2, "error": "x", "permanent": True}]}
    await client.aclose()


async def test_trip_request_body_is_typed():
    seen = []
    client = make_client(lambda r: seen.append(r) or httpx.Response(201, json={"request_id": "tr_1"}))
    await client.create_trip_request(5, device_id=7, routeid="TPE307", pathid=0, board_stopid=1001, dest_stopid="1003")
    assert json.loads(seen[0].content) == {
        "device_id": "7", "routeid": "TPE307", "pathid": 0, "board_stopid": "1001", "dest_stopid": "1003"}
    await client.aclose()
