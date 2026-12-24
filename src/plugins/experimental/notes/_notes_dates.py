"""Finds a date in what was written: ``sexta 15h``, ``amanhã``, ``tomorrow 9am``.

Portuguese and English. A match is ``sure`` when the words can hardly mean
anything but a point in time; ``segunda`` alone may well be "second".
"""

import calendar
import locale
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional, Tuple

from src.shared.i18n import tr



DAILY, WEEKLY, MONTHLY = "daily", "weekly", "monthly"
MORNING = 9

WEEKDAYS = (
    r"segunda(?:-feira)?|seg|monday|mon",
    r"ter[cç]a(?:-feira)?|ter|tuesday|tue",
    r"quarta(?:-feira)?|qua|wednesday|wed",
    r"quinta(?:-feira)?|qui|thursday|thu",
    r"sexta(?:-feira)?|sex|friday|fri",
    r"s[aá]bado|s[aá]b|saturday|sat",
    r"domingo|dom|sunday|sun",
)
MONTHS = (
    r"janeiro|january|jan",
    r"fevereiro|february|fev|feb",
    r"mar[cç]o|march|mar",
    r"abril|april|abr|apr",
    r"maio|may|mai",
    r"junho|june|jun",
    r"julho|july|jul",
    r"agosto|august|ago|aug",
    r"setembro|september|set|sep",
    r"outubro|october|out|oct",
    r"novembro|november|nov",
    r"dezembro|december|dez|dec",
)
_DAY_NAME = "|".join(f"(?P<d{i}>{names})" for i, names in enumerate(WEEKDAYS))
_MONTH_NAME = "|".join(MONTHS)

_REPEAT = (
    (DAILY, r"todos os dias|todo dia|diariamente|every day|daily"),
    (MONTHLY, r"todo m[eê]s|todos os meses|mensalmente|every month|monthly"),
    (WEEKLY, r"toda semana|semanalmente|every week|weekly"),
)
_SHORT = r"(?:seg|ter|qua|qui|sex|s[aá]b|dom|mon|tue|wed|thu|fri|sat|sun)"

_DAY = re.compile(
    r"(?P<every>tod[ao]s?\s+(?:[ao]s\s+)?|every\s+)?"
    r"(?P<lead>(?:n[ao]|on|at[eé]|until|by|pr[oó]xim[ao]|next|this|est[ae])\s+)?"
    rf"(?:{_DAY_NAME})s?\b(?!\s+passad)(?P<tail>\s+que\s+vem)?",
    re.I,
)
_WORDS = (
    (r"depois de amanh[aã]|day after tomorrow", 2),
    (r"amanh[aã]|tomorrow", 1),
    (r"hoje|today", 0),
)
_LATER = re.compile(
    r"\b(?:em|daqui a|daqui|in)\s+(?P<n>\d{1,3}|um|uma|a|an|one)\s*"
    r"(?P<unit>min(?:uto|ute)?s?|h(?:oras?|ours?|rs?)?|dias?|days?|semanas?|weeks?)\b",
    re.I,
)
_NUMERIC = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\b")
_NAMED = re.compile(
    rf"\b(?:dia\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:de\s+|of\s+)?(?P<month>{_MONTH_NAME})\b"
    rf"|\b(?P<month2>{_MONTH_NAME})\s+(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?\b",
    re.I,
)
_DAY_NUMBER = re.compile(r"\bdia\s+(\d{1,2})\b", re.I)

_AT = r"(?:(?P<at>[àa]s|at|@)\s*)"
_CLOCK = re.compile(
    rf"(?:,?\s*(?:{_AT})?)"
    r"(?:(?P<h1>\d{1,2})(?::|h)(?P<m1>\d{2})(?:\s*h|min)?(?:\s*(?P<ap1>am|pm))?"
    r"|(?P<h2>\d{1,2})\s*(?P<ap2>am|pm)"
    r"|(?P<h3>\d{1,2})\s*(?:h(?:oras|rs)?|o'clock)"
    r"|(?P<h4>\d{1,2})(?=\s+da\s+(?:manh[aã]|tarde|noite))"
    r"|(?P<noon>meio[- ]dia|noon)|(?P<midnight>meia[- ]noite|midnight))\b"
    r"(?:\s+da\s+(?P<part>manh[aã]|tarde|noite))?",
    re.I,
)
_BARE_CLOCK = re.compile(
    rf"\s*{_AT}(?P<h>\d{{1,2}})\b(?!\s*(?:/|%|\w))(?:\s+da\s+(?P<part>manh[aã]|tarde|noite))?",
    re.I,
)
_PART = re.compile(
    r"\s*,?\s*(?:(?:de|da|[àa]|in the|at|this)\s+)?"
    r"(?P<part>manh[aã]|tarde|noite|morning|afternoon|evening|night)\b",
    re.I,
)
_PART_HOUR = {"m": 9, "t": 15, "a": 15, "n": 20, "e": 20}


@dataclass(frozen=True)
class Found:
    at: int
    repeat: str
    start: int
    end: int
    sure: bool


def day_first() -> bool:
    """Is 5/1 the fifth of January here?"""
    try:
        order = locale.nl_langinfo(locale.D_FMT)
    except (AttributeError, locale.Error):
        return True
    return not order.startswith(("%m", "%D"))


def date_words(day: date, day_is_first: Optional[bool] = None) -> str:
    """``25/12/2026 09:00``, as :func:`find_date` reads it."""
    first = day_first() if day_is_first is None else day_is_first
    return f"{day:%d/%m/%Y} 09:00" if first else f"{day:%m/%d/%Y} 09:00"


def _with_part(hour: int, part: Optional[str]) -> int:
    """``3 da tarde`` is 15."""
    if part and part[0].lower() in "tn" and hour < 12:
        return hour + 12
    return hour


def _clock_after(text: str, position: int) -> Optional[Tuple[int, int, int]]:
    """The time that stands right at ``position``: ``(hour, minute, end)``."""
    found = _CLOCK.match(text, position)
    if found:
        if found["noon"]:
            hour, minute = 12, 0
        elif found["midnight"]:
            hour, minute = 0, 0
        else:
            hour = int(found["h1"] or found["h2"] or found["h3"] or found["h4"])
            minute = int(found["m1"] or 0)
            half = (found["ap1"] or found["ap2"] or "").lower()
            if half:
                if not 1 <= hour <= 12:
                    return None
                hour = hour % 12 + (12 if half == "pm" else 0)
            else:
                hour = _with_part(hour, found["part"])
        return (hour, minute, found.end()) if hour < 24 and minute < 60 else None
    found = _BARE_CLOCK.match(text, position)
    if found:
        hour = _with_part(int(found["h"]), found["part"])
        if found["at"].lower() == "at" and 1 <= hour <= 6:
            hour += 12
        return (hour, 0, found.end()) if hour < 24 else None
    found = _PART.match(text, position)
    if found:
        return _PART_HOUR[found["part"][0].lower()], 0, found.end()
    return None


def _clock_before(text: str, position: int) -> Optional[Tuple[int, int, int]]:
    """The time that ends right before ``position`` (``15h sexta``), with its
    start in the place of the end."""
    head = text[:position].rstrip(" ,")
    for start in range(max(0, len(head) - 14), len(head)):
        if start and (head[start - 1].isalnum() or head[start].isspace()):
            continue
        found = _clock_after(head, start)
        if found and found[2] == len(head):
            return found[0], found[1], start
    return None


def _month_of(name: str) -> int:
    return next(
        i for i, names in enumerate(MONTHS, 1) if re.fullmatch(names, name, re.I)
    )


def _valid(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _next_year_day(month: int, day: int, today: date) -> Optional[date]:
    """This year's date, or next year's when that one is over."""
    found = _valid(today.year, month, day)
    return found if found is None or found >= today else _valid(today.year + 1, month, day)


def _find_day(text: str, now: datetime, first_day: bool):
    """The first day named: ``(date, repeat, start, end, sure, weekday)``."""
    today = now.date()
    options = []
    for pattern, days in _WORDS:
        for found in re.finditer(rf"\b(?:{pattern})\b", text, re.I):
            # "amanhã" inside "depois de amanhã" was found already
            if any(a <= found.start() < b for _, _, a, b, _, _ in options):
                continue
            day = today + timedelta(days=days)
            options.append((day, "", found.start(), found.end(), days > 0, False))
    for repeat, pattern in _REPEAT:
        found = re.search(rf"\b(?:{pattern})\b", text, re.I)
        if found:
            options.append((today, repeat, found.start(), found.end(), True, False))
    for found in _DAY.finditer(text):
        if found.start() and text[found.start() - 1].isalnum():
            continue
        if re.search(r"\blast\s+$", text[: found.start()], re.I):
            continue
        name = next(i for i in range(7) if found[f"d{i}"])
        # "sex", "mar", "sun": too short to stand for a day on their own
        word = found[f"d{name}"]
        led = bool(found["lead"] or found["every"] or found["tail"])
        ahead = (name - today.weekday()) % 7
        options.append(
            (
                today + timedelta(days=ahead),
                WEEKLY if found["every"] else "",
                found.start(),
                found.end(),
                led and not re.fullmatch(_SHORT, word, re.I),
                True,
            )
        )
    for found in _NUMERIC.finditer(text):
        day, month = int(found[1]), int(found[2])
        if not first_day:
            day, month = month, day
        year = found[3]
        if year:
            when = _valid(int(year) + (2000 if len(year) == 2 else 0), month, day)
        else:
            when = _next_year_day(month, day, today) if 1 <= month <= 12 else None
        if when and when >= today:
            options.append((when, "", found.start(), found.end(), bool(year), False))
    for found in _NAMED.finditer(text):
        month = _month_of(found["month"] or found["month2"])
        when = _next_year_day(month, int(found["day"] or found["day2"]), today)
        if when:
            options.append((when, "", found.start(), found.end(), True, False))
    for found in _DAY_NUMBER.finditer(text):
        if any(a <= found.start() < b for _, _, a, b, _, _ in options):
            continue
        number, year, month = int(found[1]), today.year, today.month
        if number < today.day:
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        when = _valid(year, month, number)
        if when:
            options.append((when, "", found.start(), found.end(), False, False))
    return min(options, key=lambda o: (o[2], -o[3]), default=None)


def find_date(
    text: str, now: Optional[float] = None, first_day: Optional[bool] = None
) -> Optional[Found]:
    """The first date to come that ``text`` names, None without one."""
    moment = datetime.fromtimestamp(time.time() if now is None else now)
    first_day = day_first() if first_day is None else first_day

    later = _LATER.search(text)
    if later:
        amount = int(later["n"]) if later["n"].isdigit() else 1
        unit = later["unit"].lower()
        kind = {"m": "minutes", "h": "hours", "d": "days", "s": "weeks", "w": "weeks"}
        when = moment + timedelta(**{kind[unit[0]]: amount})
        end = later.end()
        if unit[0] in "dsw":
            clock = _clock_after(text, end) or (MORNING, 0, end)
            when = when.replace(hour=clock[0], minute=clock[1], second=0)
            end = clock[2]
        return _found(when, "", later.start(), end, True) if amount else None

    named = _find_day(text, moment, first_day)
    if named is None:
        # A time alone: today, or tomorrow when it is over
        for start in re.finditer(r"(?<![\w/])(?=[àa@\d]|at\b)", text, re.I):
            clock = _clock_after(text, start.start())
            if clock is None:
                continue
            when = moment.replace(hour=clock[0], minute=clock[1], second=0)
            if when <= moment:
                when += timedelta(days=1)
            sure = not text[start.start()].isdigit() or ":" in text[start.start() : clock[2]]
            return _found(when, "", start.start(), clock[2], sure)
        return None

    day, repeat, start, end, sure, weekday = named
    clock = _clock_after(text, end)
    if clock:
        end = clock[2]
        # "todo dia 9h toda sexta" is too much; "sexta 15h toda semana" isn't
        for kind, pattern in _REPEAT:
            again = re.match(rf"\s*,?\s*(?:{pattern})\b", text[end:], re.I)
            if again and not repeat:
                repeat, end = kind, end + again.end()
    else:
        before = _clock_before(text, start)
        if before:
            clock, start = before, before[2]
    if clock is None and day == moment.date() and not repeat and not weekday:
        return None
    hour, minute = (clock[0], clock[1]) if clock else (MORNING, 0)
    when = datetime(day.year, day.month, day.day, hour, minute)
    if when <= moment:
        if repeat:
            return _found(
                datetime.fromtimestamp(
                    next_after(int(when.timestamp()), repeat, moment.timestamp())
                ),
                repeat,
                start,
                end,
                True,
            )
        if not weekday:
            return None
        when += timedelta(days=7)
    return _found(when, repeat, start, end, sure or clock is not None)


def _found(when: datetime, repeat: str, start: int, end: int, sure: bool) -> Found:
    return Found(int(when.timestamp()), repeat, start, end, sure)


def next_after(at: int, repeat: str, now: float, anchor: int = 0) -> int:
    """The next time of a repeating reminder that is after ``now``.

    Args:
        at: The time that has come.
        repeat: DAILY, WEEKLY or MONTHLY.
        now: The present, in unix seconds.
        anchor: Day of the month it was set for: a 31st falls on the 28th in
            February and on the 31st again in March.
    """
    when = datetime.fromtimestamp(at)
    anchor = anchor or when.day
    while when.timestamp() <= now:
        if repeat == MONTHLY:
            year, month = (when.year + 1, 1) if when.month == 12 else (when.year, when.month + 1)
            last = calendar.monthrange(year, month)[1]
            when = when.replace(year=year, month=month, day=min(anchor, last))
        else:
            when += timedelta(days=1 if repeat == DAILY else 7)
    return int(when.timestamp())


def describe(at: int, repeat: str = "", now: Optional[float] = None) -> str:
    """``Today 15:00``, ``Friday 15:00, every week``, ``5 Jan 09:00``."""
    present = datetime.fromtimestamp(time.time() if now is None else now)
    when = datetime.fromtimestamp(at)
    days = (when.date() - present.date()).days
    if days in (0, 1, -1):
        day = {0: tr("Today"), 1: tr("Tomorrow"), -1: tr("Yesterday")}[days]
    elif 1 < days < 7:
        day = when.strftime("%A").capitalize()
    else:
        day = f"{when.day} {when.strftime('%b')}"
        if when.year != present.year:
            day += f" {when.year}"
    words = f"{day} {when:%H:%M}"
    every = {
        DAILY: tr("every day"),
        WEEKLY: tr("every week"),
        MONTHLY: tr("every month"),
    }
    return f"{words}, {every[repeat]}" if repeat in every else words
