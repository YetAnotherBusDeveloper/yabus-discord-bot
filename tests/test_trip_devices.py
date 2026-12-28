from types import SimpleNamespace
from unittest.mock import AsyncMock

from yabus_bot.cogs.trips import DevicePicker, TripsCog


async def test_track_picker_orders_targets_and_rechecks_a_withdrawn_choice():
    app = {"device_id": "7", "device_name": "Tablet", "can_start_trip": True, "last_seen_at": 12}
    push = {"device_id": "8", "device_name": "Phone", "can_start_trip": True,
            "last_seen_at": 10, "push_platform": "android"}
    inactive = {"device_id": "9", "can_start_trip": False, "last_seen_at": 18}
    api = SimpleNamespace(
        device_targets=AsyncMock(side_effect=[[push, inactive, app], [push, {**app, "can_start_trip": False}]]),
        create_trip_request=AsyncMock(),
    )
    cog = TripsCog(SimpleNamespace(api=api))
    interaction = SimpleNamespace(
        locale="en-US", user=SimpleNamespace(id=7),
        response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock(),
    )
    await cog.track.callback(cog, interaction, "TPE307", "0:1001", "0:1003")
    picker = interaction.edit_original_response.await_args.kwargs["view"]
    assert isinstance(picker, DevicePicker)
    options = picker.children[0].options
    assert [option.value for option in options] == ["7", "8"]
    assert [option.description for option in options] == ["Confirm in the app", "android"]
    interaction.data = {"values": ["7"]}
    await picker.children[0].callback(interaction)
    api.create_trip_request.assert_not_awaited()
    assert "no longer available" in interaction.edit_original_response.await_args.kwargs["content"]
