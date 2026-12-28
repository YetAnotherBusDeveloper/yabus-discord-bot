from datetime import date

from yabus_bot.formatting import day_label
from yabus_bot.timetable import Headway, day_schedule, runs_on

MONDAY, SATURDAY = date(2026, 12, 28), date(2027, 1, 2)
NEW_YEAR = date(2027, 1, 1)  # a Friday
WEEKDAYS = {"mon": 1, "tue": 1, "wed": 1, "thu": 1, "fri": 1, "sat": 0, "sun": 0, "holiday": 0}
HOLIDAYS = {**dict.fromkeys(WEEKDAYS, 0), "holiday": 1}


def trip(departure, days=WEEKDAYS, direction=0):
    return {"direction": direction, "kind": "timetable", "service_days": days,
            "payload": {"stop_times": [{"seq": 1, "departure": departure}, {"seq": 2, "departure": "23:59"}]}}


def headway(start, end, days=WEEKDAYS, direction=0):
    return {"direction": direction, "kind": "frequency", "service_days": days,
            "payload": {"start": start, "end": end, "min_headway": 10, "max_headway": 15}}


def test_entries_run_on_their_weekdays_and_flagged_holidays():
    assert runs_on(trip("05:00"), MONDAY, {}) and not runs_on(trip("05:00"), SATURDAY, {})
    assert runs_on(trip("05:00", HOLIDAYS), SATURDAY, {})
    assert not runs_on(trip("05:00", HOLIDAYS), NEW_YEAR, {})
    assert runs_on(trip("05:00", HOLIDAYS), NEW_YEAR, {NEW_YEAR: True})
    assert not runs_on(trip("05:00", HOLIDAYS), SATURDAY, {SATURDAY: False})  # a make-up working day


def test_a_days_departures_are_sorted_merged_and_grouped_by_hour():
    entries = [trip("7:05"), trip("06:40:00"), trip("06:40"), trip("07:30"), trip("05:00", direction=1),
               headway("09:00", "16:00"), headway("09:00", "16:00")]
    day = day_schedule(entries, 0, MONDAY, {})
    assert day.departures == ["06:40", "07:05", "07:30"]
    assert day.by_hour() == {"06": ["40"], "07": ["05", "30"]}
    assert day.headways == [Headway("09:00", "16:00", 10, 15)] and day.headways[0].minutes == "10–15"
    assert (day.next_after("07:05"), day.next_after("07:06"), day.next_after("08:00")) == ("07:05", "07:30", None)
    assert not day.undated
    assert not day_schedule(entries, 0, SATURDAY, {})


def test_times_without_days_are_shown_as_such():
    day = day_schedule([trip("08:30", dict.fromkeys(WEEKDAYS, 0))], 0, SATURDAY, {})
    assert day.departures == ["08:30"] and day.undated


def test_day_labels_point_out_what_is_out_of_the_ordinary():
    assert day_label("zh-TW", MONDAY) == "12/28（一）"
    assert day_label("zh-TW", SATURDAY, holiday=True) == "1/2（六）"
    assert day_label("zh-TW", NEW_YEAR, holiday=True) == "1/1（五） ・ 假日"
    assert day_label("en", SATURDAY, holiday=False) == "Sat 1/2 ・ working day"
