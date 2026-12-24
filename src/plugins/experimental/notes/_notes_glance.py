"""The overview: what comes next, a list to tick and the last notes, as tiles."""

import math
import time
from datetime import date, datetime, timedelta

from gi.repository import GLib, Gtk, Pango  # pyright: ignore

from src.plugins.experimental.calendar._agenda import reminder_counts
from src.shared.i18n import tr, trn

from . import _notes_dates as dates
from . import _notes_glance_model as model
from . import _notes_text as notes_text
from ._notes_calendar import coming_reminders
from ._notes_quick import without_date
from ._notes_videos import is_video
from ._notes_window import (
    label,
    load_texture,
    make_button,
    play_mark,
    reminder_fields,
    reminder_words,
    set_class,
    tabler,
    title_of,
)

GAP = 14
ITEMS_SHOWN = 6
DAYS_SHOWN = 7
BAR_STEP, BAR_MAX = 20, 5
CLOCK_SECONDS = 15


def lines(text, count, *classes):
    """Words that wrap to ``count`` lines and never widen their tile."""
    widget = label(text, *classes, wrap=True)
    widget.set_ellipsize(Pango.EllipsizeMode.END)
    widget.set_lines(count)
    widget.set_width_chars(1)
    widget.set_max_width_chars(1)
    widget.set_hexpand(True)
    widget.set_yalign(0)
    return widget


def column(spacing=4):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def push():
    return Gtk.Box(vexpand=True)


class Ring(Gtk.DrawingArea):
    """How much of a list is done, in the color of the text."""

    def __init__(self, part, size=96, width=13):
        super().__init__(halign=Gtk.Align.END, valign=Gtk.Align.END)
        self.set_size_request(size, size)
        self.add_css_class("glance-ring")
        self._part, self._line = part, width
        self.set_draw_func(self._draw)

    def _draw(self, _area, cr, width, height):
        color = self.get_color()
        radius = (min(width, height) - self._line) / 2
        cr.set_line_width(self._line)
        cr.set_source_rgba(color.red, color.green, color.blue, 0.22)
        cr.arc(width / 2, height / 2, radius, 0, 2 * math.pi)
        cr.stroke()
        if self._part:
            cr.set_line_cap(1)  # round
            cr.set_source_rgba(color.red, color.green, color.blue, 1)
            start = -math.pi / 2
            cr.arc(width / 2, height / 2, radius, start, start + 2 * math.pi * self._part)
            cr.stroke()


class GlanceView(Gtk.Box):
    """``actions`` is the plugin."""

    def __init__(self, actions):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=GAP)
        self.add_css_class("notes-glance")
        self.actions = actions
        self.notes = []
        self._found = None
        self._countdown = None
        self._clock = None

        header = Gtk.Box(spacing=8)
        self.day = label("", "glance-day")
        self.day.set_hexpand(True)
        header.append(self.day)
        self.all_button = make_button("", actions.open_dialog, css="glance-button")
        header.append(self.all_button)
        header.append(
            make_button(
                "", actions.close_glance, "x", tr("Close (Esc)"), "glance-button"
            )
        )
        self.append(header)

        self.grid = Gtk.Grid(
            column_spacing=GAP,
            row_spacing=GAP,
            column_homogeneous=True,
            row_homogeneous=True,
            vexpand=True,
        )
        self.append(self.grid)
        self.add_tile = self._build_add()
        # Kept, so that a refresh does not take what is being written
        self.task_entry = Gtk.Entry(placeholder_text=tr("Add a task"), hexpand=True)
        self.task_entry.add_css_class("glance-task")
        self.task_entry.set_width_chars(6)
        self.task_entry.connect("activate", lambda _: self._add_task())
        self.task_row = Gtk.Box(spacing=8)
        self.task_row.append(self.task_entry)
        self.task_row.append(
            make_button("", self._add_task, "plus", tr("Add the task"), "glance-plus")
        )
        self.connect("map", lambda _: self._start_clock())
        self.connect("unmap", lambda _: self._stop_clock())

    # Tiles

    def update(self, notes):
        """Draws the tiles again; the line being written stays."""
        self.notes = notes
        moment = datetime.now()
        self.day.set_label(
            f"{f'{moment:%A}'.capitalize()}, " + moment.strftime(tr("%-d %B"))
        )
        count = len(notes)
        self.all_button.set_label(
            tr("All notes") if not count else tr("All notes  {count}", count=count)
        )
        self._countdown = None
        writes_task = self.task_entry.is_ancestor(self.grid) and self._writes_task()
        if self.task_row.get_parent() is not None:
            self.task_row.get_parent().remove(self.task_row)
        child = self.grid.get_first_child()
        while child is not None:
            after = child.get_next_sibling()
            if child is not self.add_tile:
                self.grid.remove(child)
            child = after
        build = {
            model.NEXT: self._next,
            model.PROGRESS: self._progress,
            model.LIST: self._list,
            model.LATER: self._later,
            model.PICTURE: self._picture,
            model.DAYS: lambda _: self._days(),
            model.EMPTY: lambda _: self._box("glance-empty"),
        }
        for tile in model.arrange(notes):
            if tile.kind == model.ADD:
                if self.add_tile.get_parent() is None:
                    self._place(self.add_tile, tile)
                continue
            if tile.kind == model.TEXT:
                self._place(self._text(tile.note, tile.look), tile)
                continue
            self._place(build[tile.kind](tile.note), tile)
        if writes_task:
            self.task_entry.grab_focus_without_selecting()
        self._tell_time()

    def _place(self, widget, tile):
        self.grid.attach(widget, tile.column, tile.row, tile.width, tile.height)

    def _box(self, css):
        box = column()
        box.add_css_class("glance-tile")
        box.add_css_class(css)
        box.set_overflow(Gtk.Overflow.HIDDEN)
        return box

    def _tile(self, note, css, child):
        """A tile that opens its note."""
        button = Gtk.Button(child=child)
        button.add_css_class("glance-tile")
        button.add_css_class(css)
        button.set_overflow(Gtk.Overflow.HIDDEN)
        button.set_tooltip_text(tr("Open the note"))
        button.connect("clicked", lambda _: self.actions.open_note(note.id))
        return button

    def _next(self, note):
        if note is None:
            box = self._box("glance-next")
            box.append(label(tr("Next", ctx="agenda"), "glance-strong"))
            box.append(push())
            row = Gtk.Box(spacing=16)
            words = column(3)
            words.append(lines(tr("Nothing planned"), 1, "glance-big"))
            words.append(lines(tr("Reminders count down here"), 1))
            row.append(words)
            add = make_button(
                tr("Add a reminder"),
                lambda: self.actions.add_reminder(date.today() + timedelta(days=1)),
                css="glance-ink",
            )
            add.set_valign(Gtk.Align.END)
            row.append(add)
            box.append(row)
            return box
        body = column(0)
        self._when = label("", "glance-strong")
        body.append(self._when)
        body.append(push())
        row = Gtk.Box(spacing=16)
        words = column(3)
        words.set_valign(Gtk.Align.END)
        words.append(lines(title_of(note), 2, "glance-big"))
        about = notes_text.preview(note.description)
        if about and about != title_of(note):
            words.append(lines(about, 1))
        row.append(words)
        self._countdown = Gtk.Label(valign=Gtk.Align.END)
        self._countdown.add_css_class("glance-count")
        row.append(self._countdown)
        body.append(row)
        self._coming = note
        overlay = Gtk.Overlay(child=self._tile(note, "glance-next", body))
        buttons = Gtk.Box(spacing=6, halign=Gtk.Align.END, valign=Gtk.Align.START)
        buttons.add_css_class("glance-next-buttons")
        at = note.next_reminder
        for words, run in (
            (tr("10 min later"), lambda: self.actions.postpone(note.id, at)),
            (tr("Done"), lambda: self.actions.finish_early(note.id, at)),
        ):
            buttons.append(make_button(words, run, css="glance-ink"))
        overlay.add_overlay(buttons)
        return overlay

    def _progress(self, note):
        items = notes_text.items(note.description)
        done = sum(item.done for item in items)
        body = column()
        body.append(lines(title_of(note), 2, "glance-title"))
        body.append(push())
        row = Gtk.Box(spacing=8)
        left = len(items) - done
        words = lines(trn("{n} thing\nto go", "{n} things\nto go", left), 2)
        words.set_valign(Gtk.Align.END)
        row.append(words)
        row.append(Ring(done / len(items)))
        body.append(row)
        return self._tile(note, "glance-progress", body)

    def _list(self, note):
        box = self._box("glance-plain")
        if note is None:
            box.append(label(tr("Tasks"), "glance-title", "glance-larger"))
            box.append(
                lines(tr("Nothing to do. Write the first one below."), 3, "glance-soft")
            )
            box.append(push())
            box.append(self.task_row)
            return box
        name = Gtk.Button(child=lines(title_of(note), 2, "glance-title", "glance-larger"))
        name.add_css_class("glance-open")
        name.set_tooltip_text(tr("Open the note"))
        name.connect("clicked", lambda _: self.actions.open_note(note.id))
        box.append(name)
        items, more = model.items_shown(note, ITEMS_SHOWN)
        for item in items:
            check = Gtk.CheckButton(active=item.done)
            words = lines(item.text, 1)
            words.set_yalign(0.5)
            set_class(words, "notes-done", item.done)
            check.set_child(words)
            check.connect("toggled", self._on_done, note.id, item, words)
            box.append(check)
        if more:
            link = make_button(
                tr("{more} more", more=more),
                lambda: self.actions.open_note(note.id),
                css="glance-link",
            )
            link.set_halign(Gtk.Align.START)
            box.append(link)
        box.append(push())
        box.append(self.task_row)
        return box

    def _writes_task(self):
        root = self.get_root()
        focus = root.get_focus() if root else None
        return focus is not None and focus.is_ancestor(self.task_entry)

    def _add_task(self):
        text = self.task_entry.get_text().strip()
        self.task_entry.set_text("")
        self.task_entry.grab_focus()
        if text:
            self.actions.add_task(text)

    def _on_done(self, check, note_id, item, words):
        set_class(words, "notes-done", check.get_active())
        self.actions.set_item_done(note_id, item, check.get_active())

    def _later(self, note):
        body = column()
        body.append(lines(title_of(note), 2, "glance-title"))
        body.append(lines(reminder_words(note), 2, "glance-soft"))
        body.append(push())
        icon = tabler("repeat" if note.repeat else "bell", 44)
        icon.set_halign(Gtk.Align.END)
        body.append(icon)
        return self._tile(note, "glance-later", body)

    def _picture(self, note):
        name = note.files[0]
        texture = load_texture(self.actions.picture_path(name), 720, 720, False)
        if texture is None:
            return self._text(note)
        # An overlay does not count for the size, so a wide picture stays in.
        overlay = Gtk.Overlay(child=Gtk.Box(hexpand=True, vexpand=True))
        picture = Gtk.Picture(
            paintable=texture, content_fit=Gtk.ContentFit.COVER, can_shrink=True
        )
        overlay.add_overlay(picture)
        if is_video(name):
            overlay.add_overlay(play_mark(26))
        name = label(title_of(note), "glance-chip")
        name.set_halign(Gtk.Align.START)
        name.set_valign(Gtk.Align.END)
        name.set_max_width_chars(20)
        overlay.add_overlay(name)
        return self._tile(note, "glance-picture", overlay)

    def _text(self, note, look=""):
        body = column(8)
        body.append(lines(title_of(note), 3, "glance-title", "glance-larger"))
        text = " ".join(notes_text.to_shown(note.description).split())
        if text and text != title_of(note):
            body.append(lines(text, 4, "glance-reading"))
        css = f"glance-{look or 'raised'}"
        return self._tile(note, "glance-blue" if look == model.PICTURE else css, body)

    def _days(self):
        """The reminders of the next days; a day starts a new one."""
        box = self._box("glance-plain")
        box.set_orientation(Gtk.Orientation.HORIZONTAL)
        box.set_spacing(20)
        today = date.today()
        counts = reminder_counts(coming_reminders(self.notes))
        days = [today + timedelta(days=n) for n in range(DAYS_SHOWN)]
        total = sum(counts.get(day, 0) for day in days)
        words = column()
        words.append(label(tr("Next 7 days"), "glance-title"))
        words.append(push())
        words.append(label(str(total), "glance-number"))
        words.append(
            label(tr("reminder") if total == 1 else tr("reminders"), "glance-soft")
        )
        box.append(words)
        bars = Gtk.Box(hexpand=True, homogeneous=True)
        for day in days:
            count = counts.get(day, 0)
            line = column(6)
            line.append(push())
            bar = Gtk.Box(halign=Gtk.Align.CENTER)
            bar.add_css_class("glance-bar")
            set_class(bar, "on", count > 0)
            bar.set_size_request(24, 8 + BAR_STEP * min(count, BAR_MAX))
            line.append(bar)
            # Two letters are the same for quarta and quinta.
            name = Gtk.Label(label=f"{day:%a}"[:3].capitalize())
            set_class(name, "glance-strong", day == today)
            line.append(name)
            button = Gtk.Button(child=line)
            button.add_css_class("glance-bar-button")
            button.set_tooltip_text(
                tr(
                    "{words}: {count}. Click to add a reminder",
                    words=f"{day:%A}".capitalize(),
                    count=count,
                )
            )
            button.connect("clicked", lambda _, d=day: self.actions.add_reminder(d))
            bars.append(button)
        box.append(bars)
        return box

    # Writing

    def _build_add(self):
        box = self._box("glance-add")
        self.entry = Gtk.Entry(placeholder_text=tr("What’s on your mind?"))
        self.entry.add_css_class("glance-entry")
        self.entry.connect("changed", lambda _: self._read())
        self.entry.connect("activate", lambda _: self._save())
        box.append(self.entry)
        self.hint = lines("", 1)
        box.append(self.hint)
        box.append(push())
        row = Gtk.Box(spacing=8)
        for icon, words, run in (
            ("checkbox", tr("Add task"), self._line_to_task),
            ("note", tr("Add note"), self._line_to_note),
        ):
            row.append(make_button(words, run, icon, css="glance-ink"))
        for icon, words, run in (
            ("screenshot", tr("Screenshot"), self.actions.new_capture),
            ("video", tr("Record the screen"), self.actions.new_recording),
            ("photo", tr("Add images or videos"), self.actions.new_images),
        ):
            row.append(make_button("", run, icon, words, "glance-round"))
        box.append(row)
        self._read()
        return box

    def _read(self):
        text = self.entry.get_text()
        found = dates.find_date(text)
        self._found = found if found and found.sure else None
        if self._found:
            hint = tr(
                "Reminds you {describe}",
                describe=dates.describe(found.at, found.repeat),
            )
        else:
            hint = tr("Enter saves a note, friday 15h sets a reminder")
        self.hint.set_label(hint)

    def _save(self):
        text = self.entry.get_text().strip()
        if not text:
            return
        # Read again: "in 20 min" counts from now.
        found = dates.find_date(text) if self._found else None
        self.entry.set_text("")
        self.actions.add_line(
            without_date(text, found) if found else text,
            reminder_fields(found) if found else {},
        )

    def _line_to_note(self):
        """What was written, or an empty note to write in."""
        if self.entry.get_text().strip():
            self._save()
        else:
            self.actions.new_empty()

    def _line_to_task(self):
        text = self.entry.get_text().strip()
        if text:
            self.entry.set_text("")
            self.actions.add_task(text)
        else:
            self.task_entry.grab_focus()

    def start(self):
        """The keyboard goes to the line."""
        self.entry.grab_focus()

    # Time

    def _tell_time(self):
        if self._countdown is None:
            return
        at = self._coming.next_reminder
        words = model.countdown(at, time.time())
        self._countdown.set_label(words)
        set_class(self._countdown, "glance-count-small", " " in words)
        self._when.set_label(tr("Next: {describe}", describe=dates.describe(at)))

    def _start_clock(self):
        if self._clock is None:
            self._clock = GLib.timeout_add_seconds(CLOCK_SECONDS, self._on_clock)

    def _stop_clock(self):
        if self._clock is not None:
            GLib.source_remove(self._clock)
            self._clock = None

    def _on_clock(self):
        self._tell_time()
        return True
