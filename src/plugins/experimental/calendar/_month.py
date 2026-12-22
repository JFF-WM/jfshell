"""Pure helpers of the month grid of the calendar page."""

import ctypes
from datetime import date, timedelta
from typing import List, Tuple

ROWS = 6
MONDAY = 1  # days of the week count from Sunday, 0

# langinfo.h of glibc
_NL_TIME_WEEK_1STDAY = 0x20066
_NL_TIME_FIRST_WEEKDAY = 0x20068


def first_weekday() -> int:
    """The day a week starts on in the user's locale (0 is Sunday)."""
    try:
        langinfo = ctypes.CDLL(None).nl_langinfo
        langinfo.argtypes = [ctypes.c_int]
        langinfo.restype = ctypes.c_void_p
        origin = (langinfo(_NL_TIME_WEEK_1STDAY) or 0) & 0xFFFFFFFF
        base = {19971130: 0, 19971201: 1}[origin]
        first = ctypes.string_at(langinfo(_NL_TIME_FIRST_WEEKDAY), 1)[0]
        return (base + first - 1) % 7
    except Exception:
        return MONDAY


def month_days(year: int, month: int, first: int) -> List[date]:
    """The days of a month grid, always six weeks so its height never changes."""
    start = date(year, month, 1)
    lead = (start.isoweekday() - first) % 7
    return [start + timedelta(days=i - lead) for i in range(ROWS * 7)]


def add_months(year: int, month: int, step: int) -> Tuple[int, int]:
    """The month ``step`` months away, inside the years ``date`` can hold."""
    index = min(max(year * 12 + month - 1 + step, 12 * 2), 12 * 9998)
    return index // 12, index % 12 + 1


def year_progress(day: date) -> float:
    """How much of the year is over at the end of ``day``, from 0 to 1."""
    return day.timetuple().tm_yday / date(day.year, 12, 31).timetuple().tm_yday
