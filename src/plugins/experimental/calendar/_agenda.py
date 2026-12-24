"""What comes next: reminders and holidays, in the order they happen."""

from datetime import date, datetime
from typing import Callable, List, Mapping, NamedTuple, Sequence



from src.shared.i18n import tr

from ._calendar_holidays import format_days_until

WEEK = 7
MONTH = 31


class Reminder(NamedTuple):
    """One time a note reminds."""

    at: int  # unix seconds
    title: str
    note_id: int
    repeats: bool = False


class Entry(NamedTuple):
    """One line of the list; ``note_id`` 0 is a holiday."""

    day: date
    title: str
    when: str
    note_id: int = 0
    repeats: bool = False


def reminder_counts(reminders: Sequence[Reminder]) -> dict:
    """``{date: how many reminders}``."""
    days: dict = {}
    for reminder in reminders:
        day = date.fromtimestamp(reminder.at)
        days[day] = days.get(day, 0) + 1
    return days


def when_words(at: int, today: date, short: Callable[[date, str], str]) -> str:
    """``18:30`` today, ``Tomorrow 09:00``, ``Fri 09:00``, ``5 Jan 09:00``.

    ``short`` formats a date with a ``strftime`` pattern in the user's language.
    """
    moment = datetime.fromtimestamp(at)
    day, clock = moment.date(), f"{moment:%H:%M}"
    days = (day - today).days
    if days == 0:
        return clock
    if days == 1:
        return tr("Tomorrow {clock}", clock=clock)
    return f"{short(day, '%a' if 1 < days < WEEK else '%-d %b')} {clock}"


def upcoming(
    reminders: Sequence[Reminder],
    holidays: Mapping[date, str],
    now: datetime,
    limit: int,
    short: Callable[[date, str], str],
) -> List[Entry]:
    """The next ``limit`` entries; a note that repeats is there once."""
    today, found, seen = now.date(), [], set()
    for reminder in sorted(reminders):
        if reminder.at < now.timestamp() or reminder.note_id in seen:
            continue
        seen.add(reminder.note_id)
        entry = Entry(
            date.fromtimestamp(reminder.at),
            reminder.title,
            when_words(reminder.at, today, short),
            reminder.note_id,
            reminder.repeats,
        )
        found.append((reminder.at, entry))
    for day, name in holidays.items():
        if day >= today:
            days = (day - today).days
            when = short(day, "%-d %b") if days > MONTH else format_days_until(days)
            # A holiday comes before the reminders of its day.
            start = datetime(day.year, day.month, day.day).timestamp()
            found.append((start, Entry(day, name, when[:1].upper() + when[1:])))
    found.sort(key=lambda pair: pair[0])
    return [entry for _, entry in found[:limit]]


def on_day(
    day: date, reminders: Sequence[Reminder], holidays: Mapping[date, str]
) -> List[Entry]:
    """Everything on one day."""
    entries = [Entry(day, holidays[day], tr("Holiday"))] if day in holidays else []
    for reminder in sorted(reminders):
        moment = datetime.fromtimestamp(reminder.at)
        if moment.date() == day:
            entries.append(
                Entry(
                    day,
                    reminder.title,
                    f"{moment:%H:%M}",
                    reminder.note_id,
                    reminder.repeats,
                )
            )
    return entries
