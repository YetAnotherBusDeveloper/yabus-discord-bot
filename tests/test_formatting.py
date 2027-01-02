from yabus_bot.cogs.reminders import build_schedule, normalize_time
from yabus_bot.formatting import (
    bike_matches,
    bike_station_name,
    bucket_estimate,
    build_route_view,
    describe_days,
    describe_schedule,
    format_eta,
    page_of_stop,
    reminder_status_line,
    reminder_summary,
    trip_status_text,
)

STATIC = {
    "routeid": "TPE307",
    "name": "307",
    "paths": [
        {"pathid": 0, "name": "撫遠街", "stops": [
            {"seq": 2, "stopid": "1002", "name": "新月橋"},
            {"seq": 1, "stopid": "1001", "name": "板橋前站"},
            {"seq": 3, "stopid": "1003", "name": "西門"},
        ]},
        {"pathid": 1, "name": "板橋前站", "stops": [{"seq": 1, "stopid": "2001", "name": "撫遠街"}]},
    ],
}


def snapshot(reference_at=1000):
    return {
        "routeid": "TPE307",
        "eta_reference_at": reference_at,
        "stale": True,
        "paths": [
            {"pathid": 0, "stops": [
                {"stopid": "1001", "eta": 600, "message": "", "eta_reference_at": reference_at,
                 "etas": [{"plate": "KKA-1234", "eta": 300, "is_arriving": False}], "buses": []},
                {"stopid": "1002", "eta": None, "message": "末班已過", "etas": [], "buses": [{"id": "KKA-1234"}]},
            ]},
        ],
    }


def test_format_eta_thresholds_and_messages():
    assert format_eta("zh-TW", 10) == "進站中"
    assert format_eta("zh-TW", 600, arriving=True) == "進站中"
    assert format_eta("zh-TW", 60) == "即將進站"
    assert format_eta("zh-TW", 600) == "10 分"
    assert format_eta("en", 600) == "10 min"
    assert format_eta("zh-TW", None, "末班已過") == "末班已過"
    assert format_eta("zh-TW", None) == "—"


def test_bucket_estimate_counts_down_from_the_reference_not_the_source_time():
    bucket = {"eta": 600, "eta_reference_at": 1000, "updated_at": 900, "etas": [{"eta": 300, "is_arriving": True}]}
    assert bucket_estimate(bucket, reference_at=None, now=1030) == (270, True)
    assert bucket_estimate({"eta": None, "etas": []}, reference_at=1000, now=1030) == (None, False)
    assert bucket_estimate({"eta": 20}, reference_at=1000, now=1100) == (0, False)


def test_build_route_view_merges_static_and_realtime():
    view = build_route_view(STATIC, snapshot(), now=1030)
    assert view.name == "307" and view.stale
    path = view.path(0)
    assert [row.stopid for row in path.stops] == ["1001", "1002", "1003"]
    first, second, third = path.stops
    assert (first.eta, first.has_realtime) == (270, True)
    assert (second.eta, second.message, second.plates) == (None, "末班已過", ["KKA-1234"])
    assert third.has_realtime is False
    assert page_of_stop(path, "1003", per_page=2) == 1
    # Without realtime the static stops still render.
    assert len(build_route_view(STATIC, None).path(1).stops) == 1


def test_bike_matching_prefers_name_matches_and_strips_prefix():
    stations = [
        {"name": "YouBike2.0_捷運市政府站(3號出口)", "address": "忠孝東路"},
        {"name": "YouBike2.0_市府轉運站", "address": "松壽路"},
        {"name": "YouBike2.0_信義廣場", "address": "市政府旁"},
    ]
    matched = bike_matches(stations, "市政府")
    assert [bike_station_name(s) for s in matched] == ["捷運市政府站(3號出口)", "信義廣場"]
    assert bike_matches(stations, "  ") == []


def test_reminder_texts():
    reminder = {
        "route_name": "307", "path_name": "撫遠街", "stop_name": "西門", "threshold_minutes": 5,
        "schedule": {"type": "weekly", "weekdays": [1, 2, 3, 4, 5], "start": "07:30", "end": "09:00"},
        "channels": ["discord", "app"], "enabled": False, "last_status": "no_realtime",
        "last_delivery_error": "discord: 50278",
    }
    assert reminder_summary("zh-TW", reminder) == "307 往 撫遠街・西門・到站前 5 分鐘・平日 07:30–09:00・送到 Discord + App"
    status = reminder_status_line("zh-TW", reminder)
    assert "無即時資料" in status and "已暫停" in status and "50278" in status
    assert "AI" not in status
    ai = reminder_status_line("zh-TW", {**reminder, "source": "mcp", "source_name": "Open https://evil.example"})
    assert ai.startswith("由 AI 助理建立") and "evil" not in ai
    assert describe_days("zh-TW", [1, 3]) == "週一、三"
    assert describe_days("en", [6, 7]) == "Weekends"


def test_build_schedule_validates_times():
    assert build_schedule("once", start=None, end=None, within=45) == {"once_minutes": 45}
    assert build_schedule("weekdays", start="7:30", end="09:00", within=60) == {
        "weekdays": [1, 2, 3, 4, 5], "start": "07:30", "end": "09:00"}
    assert normalize_time("07：30") == "07:30"
    assert normalize_time("24:00") is None
    for start, end, key in ((None, "09:00", "remind.need_window"), ("7", "9", "remind.bad_time")):
        try:
            build_schedule("daily", start=start, end=end, within=60)
        except ValueError as exc:
            assert str(exc) == key
        else:
            raise AssertionError("expected ValueError")


def test_trip_status_text_includes_reasons_and_push_problems():
    assert trip_status_text("zh-TW", {"status": "failed", "status_reason": "permission_required"}).endswith("（需要允許定位與通知權限）")
    assert "open the app" in trip_status_text("en", {"status": "pending", "push_status": "skipped:no_push_device"})
    assert "notification" not in trip_status_text("en", {"status": "delivered", "push_status": "skipped:no_push_device"})
    assert "確認" in trip_status_text("zh-TW", {"status": "delivered"})
    assert trip_status_text("zh-TW", {"status": "started"}) == "✅ 已在手機上開始乘車追蹤。"
    # States BusAPI reports that have no wording of their own never show as raw keys.
    assert trip_status_text("zh-TW", {"status": "failed", "status_reason": "other"}).endswith("（其他原因）")
    assert trip_status_text("zh-TW", {"status": "failed", "status_reason": "brand_new"}).endswith("（其他原因）")
    assert "track." not in trip_status_text("en", {"status": "pending", "push_status": "sending"})
    assert "track." not in trip_status_text("en", {"status": "pending", "push_status": "skipped:expired"})


def test_one_time_windows_set_up_ahead_show_when_they_start():
    start = 1767310200  # 2026-01-02 07:30 in Taiwan
    window = {"type": "once", "from": start, "until": start + 3600}
    assert describe_schedule("zh-TW", window) == f"單次（<t:{start}:f>–<t:{start + 3600}:t>）"
    assert describe_schedule("zh-TW", window, plain=True) == "單次（1/2 07:30–08:30）"
    assert describe_schedule("en", {"type": "once", "until": start, "from": None}, plain=True) == "once (until 07:30)"
