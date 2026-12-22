"""Tests: the list of what comes next."""

from datetime import date, datetime

from src.plugins.experimental.calendar._agenda import (
    Reminder,
    on_day,
    reminder_counts,
    upcoming,
)

NOW = datetime(2026, 12, 22, 17, 30)
HOLIDAYS = {date(2026, 12, 25): "Natal", date(2027, 4, 21): "Tiradentes"}


def _at(*moment):
    return int(datetime(*moment).timestamp())


def _short(day, pattern):
    return day.strftime(pattern)


def _next(reminders, holidays=HOLIDAYS, limit=9, now=NOW):
    return [
        (e.title, e.when) for e in upcoming(reminders, holidays, now, limit, _short)
    ]


def test_reminders_and_holidays_come_in_order():
    reminders = [
        Reminder(_at(2026, 12, 25, 15), "party", 3),
        Reminder(_at(2026, 12, 23, 9), "bill", 2),
        Reminder(_at(2026, 12, 22, 18, 30), "bank", 1),
        Reminder(_at(2026, 12, 22, 8), "heard", 4),
        Reminder(_at(2027, 1, 5, 9), "trip", 5),
    ]
    assert _next(reminders) == [
        ("bank", "18:30"),
        ("bill", "Tomorrow 09:00"),
        ("Natal", "In 3 days"),
        ("party", "Fri 15:00"),
        ("trip", "5 Jan 09:00"),
        ("Tiradentes", "21 Apr"),
    ]
    assert len(_next(reminders, limit=3)) == 3


def test_a_note_that_repeats_is_there_once():
    daily = [Reminder(_at(2026, 12, d, 9), "pills", 1, True) for d in (23, 24, 25)]
    assert _next(daily, {}) == [("pills", "Tomorrow 09:00")]
    assert reminder_counts(daily)[date(2026, 12, 24)] == 1


def test_a_holiday_today():
    now = datetime(2026, 12, 25, 20)
    assert _next([], now=now, limit=1) == [("Natal", "Today")]


def test_one_day():
    day = date(2026, 12, 25)
    party = Reminder(_at(2026, 12, 25, 15), "party", 3)
    other = Reminder(_at(2026, 12, 26, 15), "other", 4)
    entries = on_day(day, [other, party], HOLIDAYS)
    assert [(e.title, e.when, e.note_id) for e in entries] == [
        ("Natal", "Holiday", 0),
        ("party", "15:00", 3),
    ]
    assert on_day(date(2026, 12, 24), [party], HOLIDAYS) == []
