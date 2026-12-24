"""Tests: days on the calendar, the quick line, and what waits on screen."""

from datetime import date, datetime

from src.plugins.experimental.dbus.notification._activate import waits_for_answer
from src.plugins.experimental.notes._notes_calendar import coming_reminders
from src.plugins.experimental.notes._notes_dates import date_words, find_date
from src.plugins.experimental.notes._notes_manager import Note, done_early, later_than
from src.plugins.experimental.notes._notes_quick import without_date

NOW = datetime(2026, 12, 22, 10, 30).timestamp()


def test_every_time_of_a_reminder_is_handed_to_the_calendar():
    at = int(datetime(2026, 12, 25, 15).timestamp())
    once = Note(1, "a", "", at, 0, 1, 0)
    weekly = once._replace(id=2, repeat="weekly")
    never = Note(3, "b", "", 0, 0, 0, 0)
    found = coming_reminders([weekly, once, never], NOW)
    assert [r.note_id for r in found[:3]] == [1, 2, 2]
    assert [date.fromtimestamp(r.at) for r in found[1:4]] == [
        date(2026, 12, 25),
        date(2027, 1, 1),
        date(2027, 1, 8),
    ]
    assert found[1].repeats and not found[0].repeats


def test_a_reminder_far_away_is_there_once():
    at = int(datetime(2027, 12, 25, 15).timestamp())
    (found,) = coming_reminders([Note(1, "a", "", at, 0, 1, 0, repeat="weekly")], NOW)
    assert found.at == at


def test_the_date_of_a_day_is_read_back():
    for first in (True, False):
        text = "gift " + date_words(date(2028, 1, 5), first)
        found = find_date(text, NOW, first)
        assert datetime.fromtimestamp(found.at) == datetime(2028, 1, 5, 9)
        assert without_date(text, found) == "gift"


def quick(text):
    return without_date(text, find_date(text, NOW, True))


def test_the_date_leaves_the_line():
    assert quick("postar o clipe sexta 15h #live") == "postar o clipe #live"
    assert quick("reunião na sexta sobre IA") == "reunião sobre IA"
    assert quick("amanhã 9h #casa") == "amanhã 9h #casa"


def test_only_urgent_ones_without_a_timeout_wait():
    urgent = {"hints": {"urgency": 2}, "expire_timeout": 0}
    assert waits_for_answer(urgent)
    assert waits_for_answer({**urgent, "expire_timeout": -1})
    assert not waits_for_answer({**urgent, "expire_timeout": 5000})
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
