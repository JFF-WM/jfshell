from datetime import date

from src.plugins.experimental.calendar._month import (
    add_months,
    first_weekday,
    month_days,
    year_progress,
)


def test_a_month_starts_on_the_first_day_of_the_week():
    days = month_days(2026, 12, 0)
    assert len(days) == 42
    assert days[0] == date(2026, 11, 29)
    assert days[-1] == date(2027, 1, 9)
    assert month_days(2026, 12, 1)[0] == date(2026, 11, 30)


def test_a_month_that_starts_with_the_week_has_no_lead():
    assert month_days(2026, 11, 0)[0] == date(2026, 11, 1)
    assert month_days(2026, 11, 1)[0] == date(2026, 10, 26)


def test_add_months_crosses_years():
    assert add_months(2026, 12, 1) == (2027, 1)
    assert add_months(2026, 1, -1) == (2025, 12)
    assert add_months(2, 1, -50) == (2, 1)


def test_year_progress():
    assert year_progress(date(2026, 12, 31)) == 1
    assert round(year_progress(date(2026, 12, 22)), 3) == 0.975


def test_first_weekday_is_a_day():
    assert first_weekday() in range(7)
