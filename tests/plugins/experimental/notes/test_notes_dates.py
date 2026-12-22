"""Tests: dates in what was written (_notes_dates.py)."""

from datetime import datetime

import pytest

from src.plugins.experimental.notes import _notes_dates as dates

# A Tuesday
NOW = datetime(2026, 12, 22, 10, 30).timestamp()


def find(text, first_day=True):
    return dates.find_date(text, NOW, first_day)


@pytest.mark.parametrize(
    "text, when, words",
    [
        ("postar o clipe sexta 15h #live", (12, 25, 15, 0), "sexta 15h"),
        ("ligar amanhã às 18:30", (12, 23, 18, 30), "amanhã às 18:30"),
        ("amanha", (12, 23, 9, 0), "amanha"),
        ("tomorrow 9am", (12, 23, 9, 0), "tomorrow 9am"),
        ("depois de amanhã de manhã", (12, 24, 9, 0), "depois de amanhã de manhã"),
        ("na sexta", (12, 25, 9, 0), "na sexta"),
        ("sexta que vem 3 da tarde", (12, 25, 15, 0), "sexta que vem 3 da tarde"),
        ("15h sexta", (12, 25, 15, 0), "15h sexta"),
        ("terça 10h", (12, 29, 10, 0), "terça 10h"),
        ("em 20 min", (12, 22, 10, 50), "em 20 min"),
        ("daqui a 2 horas", (12, 22, 12, 30), "daqui a 2 horas"),
        ("hoje à noite", (12, 22, 20, 0), "hoje à noite"),
        ("25 de dezembro", (12, 25, 9, 0), "25 de dezembro"),
        ("dec 25 at noon", (12, 25, 12, 0), "dec 25 at noon"),
        ("reunião às 15", (12, 22, 15, 0), "às 15"),
        ("dinner at 9:00", (12, 23, 9, 0), "at 9:00"),
    ],
)
def test_sure_dates(text, when, words):
    found = find(text)
    month, day, hour, minute = when
    assert datetime.fromtimestamp(found.at) == datetime(2026, month, day, hour, minute)
    assert text[found.start : found.end] == words
    assert found.sure and not found.repeat


@pytest.mark.parametrize(
    "text",
    ["segunda tentativa", "friday", "trabalhei 15h", "version 3/4 done", "5/1"],
)
def test_what_can_mean_something_else_is_not_sure(text):
    assert find(text) and not find(text).sure


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hoje fui dormir",
        "hoje 8h",
        "sexy lady",
        "o mar está lindo",
        "at home",
        "assistir as 3 temporadas",
        "sexta passada",
        "last friday",
        "32/13",
    ],
)
def test_no_date(text):
    assert find(text) is None


def test_repeating():
    for text, repeat, day in (
        ("toda sexta 15h", dates.WEEKLY, 25),
        ("todo dia 9h", dates.DAILY, 23),
        ("every monday at 3", dates.WEEKLY, 28),
        ("sexta 15h30 toda semana", dates.WEEKLY, 25),
    ):
        found = find(text)
        assert found.repeat == repeat and found.sure
        assert datetime.fromtimestamp(found.at).day == day


def test_order_of_day_and_month():
    assert datetime.fromtimestamp(find("5/1").at).month == 1
    assert datetime.fromtimestamp(find("5/1", first_day=False).at).month == 5


def stamp(*parts):
    return int(datetime(*parts).timestamp())


def test_next_after():
    assert dates.next_after(stamp(2026, 1, 1, 8), "daily", stamp(2026, 1, 3, 9)) == stamp(
        2026, 1, 4, 8
    )
    february = dates.next_after(
        stamp(2027, 1, 31, 8), "monthly", stamp(2027, 1, 31, 8), 31
    )
    assert february == stamp(2027, 2, 28, 8)
    assert dates.next_after(february, "monthly", february, 31) == stamp(2027, 3, 31, 8)


def test_describe():
    assert dates.describe(stamp(2026, 12, 22, 15), now=NOW) == "Today 15:00"
    assert dates.describe(stamp(2026, 12, 23, 9), "daily", NOW) == (
        "Tomorrow 09:00, every day"
    )
    assert dates.describe(stamp(2027, 1, 5, 9), now=NOW).endswith("2027 09:00")
