"""Tests: days on the calendar, the quick line, and what waits on screen."""

from datetime import date, datetime

from src.plugins.experimental.dbus.notification._activate import waits_for_answer
from src.plugins.experimental.notes._notes_calendar import reminder_days
from src.plugins.experimental.notes._notes_dates import find_date
from src.plugins.experimental.notes._notes_manager import Note, done_early, later_than
from src.plugins.experimental.notes._notes_quick import without_date

NOW = datetime(2026, 12, 22, 10, 30).timestamp()


def test_days_of_reminders():
    at = int(datetime(2026, 12, 25, 15).timestamp())
    once = Note(1, "a", "", at, 0, 1, 0)
    days = reminder_days([once, once._replace(repeat="weekly"), Note(2, "b", "", 0, 0, 0, 0)], NOW)
    assert days[date(2026, 12, 25)] == 2
    assert days[date(2027, 1, 1)] == days[date(2027, 1, 8)] == 1
    assert date(2026, 12, 26) not in days


def quick(text):
    return without_date(text, find_date(text, NOW, True))


def test_the_date_leaves_the_line():
    assert quick("postar o clipe sexta 15h #live") == "postar o clipe #live"
    assert quick("reunião na sexta sobre IA") == "reunião sobre IA"
    assert quick("amanhã 9h #casa") == "amanhã 9h #casa"


def test_only_urgent_ones_without_a_timeout_wait():
    urgent = {"hints": {"urgency": 2}, "expire_timeout": 0}
    assert waits_for_answer(urgent)
    assert not waits_for_answer({**urgent, "expire_timeout": -1})
    assert not waits_for_answer({"hints": {"urgency": 1}, "expire_timeout": 0})
    assert not waits_for_answer({"hints": None, "expire_timeout": 0})


def test_a_reminder_can_be_dealt_with_before_its_time():
    at = int(datetime(2026, 12, 25, 15).timestamp())
    once = Note(1, "a", "", at, 0, 1, 0)
    assert done_early(once, at)["remind_remaining"] == 0
    weekly = once._replace(repeat="weekly")
    assert done_early(weekly, at)["remind_at"] == at + 7 * 86400
    # Later: heard once more, and not at the first time.
    later = later_than(once, at, 600)
    assert (later["snooze_at"], later["remind_at"]) == (at + 600, 0)
    snoozed = once._replace(remind_at=0, remind_remaining=0, snooze_at=at)
    assert done_early(snoozed, at) == {"snooze_at": 0}
