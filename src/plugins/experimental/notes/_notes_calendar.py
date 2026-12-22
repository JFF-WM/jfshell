"""Hands the reminders of the notes to the calendar of the clock popover."""

import time

from gi.repository import GLib  # pyright: ignore

from src.plugins.experimental.calendar._agenda import Reminder

from ._notes_dates import next_after
from ._notes_window import title_of

DAYS_AHEAD = 92
TRIES = 10


def coming_reminders(notes, now=None):
    """Every time the notes remind in the next months, and at least once each."""
    end = (time.time() if now is None else now) + DAYS_AHEAD * 86400
    found = []
    for note in notes:
        at, repeats = note.next_reminder, bool(note.repeat and note.reminds)
        if not at:
            continue
        found.append(Reminder(at, title_of(note), note.id, repeats))
        anchor = note.remind_interval if note.repeat == "monthly" else 0
        while repeats:
            at = next_after(max(at, note.remind_at), note.repeat, at, anchor)
            if at > end:
                break
            found.append(Reminder(at, title_of(note), note.id, repeats))
    return sorted(found)


class CalendarNotes:
    """Finds the calendar plugin, which may load later."""

    def __init__(self, find_calendar, on_open, on_add, on_shown, logger):
        self._find = find_calendar
        self._on_open = on_open
        self._on_add = on_add
        self._on_shown = on_shown
        self._logger = logger
        self._tries = 0
        self._source = GLib.timeout_add_seconds(1, self._attach)
        self._calendar = self._popover = self._handler = None

    def _attach(self):
        calendar = self._find()
        popover = getattr(calendar, "popover_calendar", None)
        if popover is None or not hasattr(calendar, "set_reminders"):
            self._tries += 1
            if self._tries < TRIES:
                return True
            self._logger.warning("Notes: calendar not available, no reminders in it.")
            self._source = None
            return False
        self._source = None
        self._calendar, self._popover = calendar, popover
        self._handler = popover.connect(
            "notify::visible", lambda p, _: p.get_visible() and self._on_shown()
        )
        self._on_shown()
        return False

    def close(self):
        if self._source is not None:
            GLib.source_remove(self._source)
            self._source = None
        if self._calendar is not None:
            self._popover.disconnect(self._handler)
            self._calendar.set_reminders([], None, None)
        self._calendar = self._popover = self._handler = None

    def update(self, notes):
        if self._calendar is not None:
            self._calendar.set_reminders(
                coming_reminders(notes), self._on_open, self._on_add
            )
