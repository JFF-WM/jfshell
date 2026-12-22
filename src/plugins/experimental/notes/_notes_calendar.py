"""The notes below the month of the clock popover, and the days that remind."""

import time
from datetime import date

from gi.repository import GLib, Gtk, Pango  # pyright: ignore

from ._notes_dates import next_after
from ._notes_format import format_age, format_created, split_content
from ._notes_window import reminder_words, title_of

DAYS_AHEAD = 92
NOTES_SHOWN = 20
TRIES = 10


def reminder_days(notes, now=None):
    """``{date: how many reminders}`` for the next months."""
    now = time.time() if now is None else now
    days = {}
    for note in notes:
        at = note.next_reminder
        while at and at <= now + DAYS_AHEAD * 86400:
            day = date.fromtimestamp(at)
            days[day] = days.get(day, 0) + 1
            if not note.repeat or not note.reminds:
                break
            anchor = note.remind_interval if note.repeat == "monthly" else 0
            at = next_after(max(at, note.remind_at), note.repeat, at, anchor)
    return days


class CalendarNotes:
    """Adds the list to the calendar plugin, which may load later."""

    def __init__(self, find_calendar, on_open, on_shown, logger):
        self._find = find_calendar
        self._on_open = on_open
        self._on_shown = on_shown
        self._logger = logger
        self._tries = 0
        self._source = GLib.timeout_add_seconds(1, self._attach)
        self._grid = self._popover = self._handler = None
        self._box = self._scroll = None

    def _attach(self):
        calendar = self._find()
        self._grid = getattr(calendar, "grid", None)
        self._popover = getattr(calendar, "popover_calendar", None)
        if self._grid is None or self._popover is None:
            self._grid = self._popover = None
            self._tries += 1
            if self._tries < TRIES:
                return True
            self._logger.warning("Notes: calendar not available, list not added.")
            self._source = None
            return False
        self._source = None
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._box.add_css_class("calendar-card")
        self._box.add_css_class("calendar-notes")
        self._box.set_hexpand(True)
        self._box.set_visible(False)
        self._scroll = Gtk.ScrolledWindow(vexpand=True)
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_propagate_natural_height(True)
        self._scroll.set_min_content_height(130)
        self._scroll.set_max_content_height(150)
        self._box.append(self._scroll)
        self._grid.attach(self._box, 0, 1, 1, 1)
        self._handler = self._popover.connect(
            "notify::visible", lambda p, _: p.get_visible() and self._on_shown()
        )
        self._on_shown()
        return False

    def close(self):
        if self._source is not None:
            GLib.source_remove(self._source)
            self._source = None
        if self._popover is not None and self._handler:
            self._popover.disconnect(self._handler)
        if self._grid is not None and self._box is not None:
            self._grid.remove(self._box)
        self._grid = self._popover = self._handler = None
        self._box = self._scroll = None

    def update(self, notes):
        """The next reminders first, then the last changed notes."""
        if self._scroll is None:
            return
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.add_css_class("calendar-notes-list")
        listbox.connect("row-activated", self._on_activated)
        ordered = sorted(
            notes, key=lambda n: (n.next_reminder or float("inf"), -n.updated)
        )[:NOTES_SHOWN]
        for note in ordered:
            listbox.append(self._row(note))
        self._scroll.set_child(listbox)
        self._box.set_visible(bool(ordered))
        calendar = self._find()
        if hasattr(calendar, "set_note_days"):
            calendar.set_note_days(reminder_days(notes), has_list=bool(ordered))

    def _on_activated(self, _listbox, row):
        self._popover.popdown()
        self._on_open(row.note_id)

    @staticmethod
    def _row(note):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("calendar-note-row")
        title = Gtk.Label(
            label=title_of(note), xalign=0, ellipsize=Pango.EllipsizeMode.END
        )
        title.set_max_width_chars(20)
        title.add_css_class("calendar-note-title")
        info = Gtk.Label(
            label=reminder_words(note) or f"Edited {format_age(note.updated).lower()}",
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
        )
        info.add_css_class("calendar-note-info")
        box.append(title)
        box.append(info)
        row = Gtk.ListBoxRow(child=box)
        row.note_id = note.id
        row.set_cursor_from_name("pointer")
        stamp = split_content(note.content)[0]
        if stamp:
            row.set_tooltip_text(f"Created {format_created(stamp)}")
        return row
