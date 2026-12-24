"""One line, written down without opening the notes."""

from gi.repository import Gtk  # pyright: ignore

from src.shared.app_names import app_name
from src.shared.i18n import tr

from . import _notes_dates as dates
from . import _notes_text as notes_text
from ._notes_window import label, make_button, reminder_fields, set_class, tabler

WIDTH = 560


def without_date(text, found):
    """The line without the words of its date, unless nothing else is left."""
    rest = " ".join((text[: found.start] + " " + text[found.end :]).split())
    rest = rest.strip(" ,;-")
    return rest if notes_text.TAG.sub("", rest).strip() else " ".join(text.split())


class QuickNote(Gtk.Box):
    """``on_save(title, fields)`` gets the line, ``on_close()`` ends it."""

    def __init__(self, on_save, on_close):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.add_css_class("notes-box")
        self.add_css_class("notes-quick")
        self.set_size_request(WIDTH, -1)
        self._on_save = on_save
        self._on_close = on_close
        self._app = ""
        self._tied = False
        self._found = None
        self._refused = None

        line = Gtk.Box(spacing=10)
        line.append(tabler("pencil", 19))
        self.entry = Gtk.Entry(placeholder_text=tr("Write it down"), hexpand=True)
        self.entry.add_css_class("notes-quick-entry")
        self.entry.connect("changed", lambda _: self._read())
        self.entry.connect("activate", lambda _: self._save())
        line.append(self.entry)
        line.append(make_button(tr("Save"), self._save, css="notes-go"))
        self.append(line)

        facts = Gtk.Box(spacing=7)
        self.reminder = Gtk.Box(spacing=6)
        self.reminder.add_css_class("notes-reminder")
        self.reminder.append(tabler("bell", 15))
        self.when = label()
        self.reminder.append(self.when)
        self.reminder.append(make_button("", self._refuse, "x", tr("No reminder")))
        facts.append(self.reminder)
        self.tags = label("", "notes-tags")
        facts.append(self.tags)
        self.app_button = make_button("", self._tie, "app-window", css="notes-filter")
        facts.append(self.app_button)
        self.hint = label(tr("friday 15h sets a reminder, #word a tag"), "notes-dim")
        facts.append(self.hint)
        self.append(facts)

    def start(self, app, date_words=""):
        """An empty line, or one that only misses what to do at ``date_words``;
        ``app`` is the one the user is in."""
        self._app, self._tied, self._refused = app, False, None
        self.entry.set_text(f" {date_words}" if date_words else "")
        self.app_button.set_visible(bool(app))
        self._read()
        self.entry.grab_focus_without_selecting()
        self.entry.set_position(0)

    def _read(self):
        text = self.entry.get_text()
        found = dates.find_date(text)
        words = text[found.start : found.end].lower() if found else None
        self._found = found if found and found.sure and words != self._refused else None
        self.reminder.set_visible(self._found is not None)
        if self._found:
            self.when.set_label(dates.describe(self._found.at, self._found.repeat))
        tags = notes_text.tags(text)
        self.tags.set_label(" ".join(f"#{tag}" for tag in tags))
        self.tags.set_visible(bool(tags))
        self.hint.set_visible(not text)
        self._show_app()

    def _show_app(self):
        set_class(self.app_button, "on", self._tied)
        words = (
            tr("Shows up with {app_name}", app_name=app_name(self._app))
            if self._tied
            else (tr("Tie to {app_name}", app_name=app_name(self._app)))
        )
        child = self.app_button.get_child()
        if isinstance(child, Gtk.Box):
            child.get_last_child().set_label(words)
        else:
            box = Gtk.Box(spacing=7)
            box.append(tabler("app-window", 15))
            box.append(Gtk.Label(label=words))
            self.app_button.set_child(box)

    def _tie(self):
        self._tied = not self._tied
        self._show_app()

    def _refuse(self):
        text = self.entry.get_text()
        self._refused = text[self._found.start : self._found.end].lower()
        self._read()
        self.entry.grab_focus_without_selecting()

    def _save(self):
        text = self.entry.get_text().strip()
        if text:
            # Read again: "in 20 min" counts from now.
            found = dates.find_date(text) if self._found else None
            fields = reminder_fields(found) if found else {}
            if self._tied:
                fields["app"] = self._app
            self._on_save(without_date(text, found) if found else text, fields)
        self._on_close()
