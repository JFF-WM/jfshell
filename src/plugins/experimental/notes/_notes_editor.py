"""The text of a note: written in place, with boxes, tags, links and dates."""

import re

from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from . import _notes_text as notes_text

_BOX = re.compile(r"^(\s*)([☐☑]) ?")
# What people write to start a checklist
_TYPED_BOX = re.compile(r"^(\s*)(?:[-*] )?\[( |x)?\] $", re.I)
# Colors for dark and for light grounds
_ACCENT = ("#8ec3ff", "#1a5fb4")
_DATE = ("#5a4413", "#f9e2a6")


class NoteEditor(Gtk.TextView):
    """``on_change()`` is called for what the user changes, not for ``load``."""

    def __init__(self, on_change):
        super().__init__(
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=4,
            bottom_margin=14,
            pixels_below_lines=3,
            vexpand=True,
        )
        self._on_change = on_change
        self._loading = False
        buffer = self.get_buffer()
        tag = buffer.create_tag
        self._styles = {
            "box": tag("box", scale=1.25, weight=Pango.Weight.BOLD),
            "done": tag("done", strikethrough=True),
            "tag": tag("tag", weight=Pango.Weight.MEDIUM),
            "link": tag("link", underline=Pango.Underline.SINGLE),
            "date": tag("date"),
        }
        self._date = None
        buffer.connect("changed", self._changed)

        click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._on_pressed)
        self.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)
        self.connect("map", lambda _: self._color())

    # The text

    def shown(self):
        buffer = self.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    def stored(self):
        return notes_text.to_stored(self.shown())

    def load(self, stored):
        """Puts another note in; its first state can't be undone away."""
        self._loading = True
        buffer = self.get_buffer()
        buffer.begin_irreversible_action()
        buffer.set_text(notes_text.to_shown(stored))
        buffer.end_irreversible_action()
        self._loading = False
        self._date = None
        self._style()

    def mark_date(self, span):
        """Colors the words of the reminder: ``(start, end)`` or None."""
        if span != self._date:
            self._date = span
            self._style()

    def _changed(self, _buffer):
        if self._loading:
            return
        self._style()
        self._on_change()

    # Looks

    def _color(self):
        color = self.get_color()
        light_ground = color.red + color.green + color.blue < 1.5
        for name in ("box", "tag", "link"):
            self._styles[name].props.foreground = _ACCENT[light_ground]
        self._styles["date"].props.background = _DATE[light_ground]
        color.alpha = 0.55
        self._styles["done"].props.foreground_rgba = color

    def _style(self):
        buffer = self.get_buffer()
        text = self.shown()
        for style in self._styles.values():
            buffer.remove_tag(style, buffer.get_start_iter(), buffer.get_end_iter())

        def paint(name, start, end):
            buffer.apply_tag(
                self._styles[name],
                buffer.get_iter_at_offset(start),
                buffer.get_iter_at_offset(end),
            )

        offset = 0
        for line in text.split("\n"):
            found = _BOX.match(line)
            if found:
                paint("box", offset + found.start(2), offset + found.end(2))
                if found[2] == "☑":
                    paint("done", offset + found.end(), offset + len(line))
            offset += len(line) + 1
        for found in notes_text.TAG.finditer(text):
            paint("tag", *found.span())
        for found in notes_text.LINK.finditer(text):
            paint("link", *found.span())
        if self._date and self._date[1] <= len(text):
            paint("date", *self._date)

    # Boxes

    def _line(self, number):
        """The start of a line and its text."""
        buffer = self.get_buffer()
        _, start = buffer.get_iter_at_line(number)
        end = start.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        return start, buffer.get_text(start, end, True)

    def _put_box(self, number, box):
        """Sets the box of a line; None takes it away."""
        buffer = self.get_buffer()
        start, text = self._line(number)
        found = _BOX.match(text)
        at = start.get_offset() + (
            found.start(2) if found else len(text) - len(text.lstrip())
        )
        if found:
            buffer.delete(
                buffer.get_iter_at_offset(at),
                buffer.get_iter_at_offset(start.get_offset() + found.end()),
            )
        if box:
            buffer.insert(buffer.get_iter_at_offset(at), box)

    def toggle_list(self):
        """Makes the chosen lines items, or plain lines when they all are."""
        buffer = self.get_buffer()
        bounds = buffer.get_selection_bounds()
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        first, last = (
            (bounds[0].get_line(), bounds[1].get_line())
            if bounds
            else (cursor.get_line(), cursor.get_line())
        )
        lines = range(first, last + 1)
        boxed = all(_BOX.match(self._line(number)[1]) for number in lines)
        buffer.begin_user_action()
        for number in lines:
            has_box = _BOX.match(self._line(number)[1])
            if boxed:
                self._put_box(number, None)
            elif not has_box:
                self._put_box(number, notes_text.OPEN_BOX)
        buffer.end_user_action()
        self.grab_focus()

    def _on_key(self, _controller, key, _code, state):
        plain = not state & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.SHIFT_MASK
            | Gdk.ModifierType.ALT_MASK
        )
        buffer = self.get_buffer()
        if not plain or buffer.get_has_selection():
            return False
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        number = cursor.get_line()
        start, text = self._line(number)
        column = cursor.get_offset() - start.get_offset()
        found = _BOX.match(text)
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and found:
            if column < found.end():
                return False
            if not text[found.end() :].strip():
                # Enter on an empty item ends the list.
                self._put_box(number, None)
                return True
            buffer.insert_at_cursor(f"\n{found[1]}{notes_text.OPEN_BOX}")
            self.scroll_mark_onscreen(buffer.get_insert())
            return True
        if key == Gdk.KEY_BackSpace and found and column == found.end():
            self._put_box(number, None)
            return True
        if key == Gdk.KEY_space:
            typed = _TYPED_BOX.match(text[:column] + " ")
            if typed:
                box = notes_text.OPEN_BOX
                if (typed[2] or " ").lower() == "x":
                    box = notes_text.DONE_BOX
                buffer.begin_user_action()
                end = buffer.get_iter_at_offset(start.get_offset() + column)
                buffer.delete(start, end)
                buffer.insert_at_cursor(typed[1] + box)
                buffer.end_user_action()
                return True
        return False

    # The mouse

    def _spot(self, x, y):
        """What is under the pointer: ``(kind, value)`` or None."""
        x, y = self.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        inside, place = self.get_iter_at_location(x, y)
        if not inside:
            return None
        start, text = self._line(place.get_line())
        column = place.get_offset() - start.get_offset()
        found = _BOX.match(text)
        if found and found.start(2) <= column < found.end():
            return "box", place.get_line()
        for link in notes_text.LINK.finditer(text):
            if link.start() <= column < link.end():
                return "link", link[0]
        return None

    def _on_pressed(self, gesture, _presses, x, y):
        spot = self._spot(x, y)
        if spot is None:
            return
        kind, value = spot
        held = gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK
        if kind == "box":
            done = _BOX.match(self._line(value)[1])[2] == "☑"
            buffer = self.get_buffer()
            buffer.begin_user_action()
            self._put_box(
                value, notes_text.OPEN_BOX if done else notes_text.DONE_BOX
            )
            buffer.end_user_action()
        elif held:
            try:
                Gio.AppInfo.launch_default_for_uri(value, None)
            except GLib.Error:
                return
        else:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_motion(self, _controller, x, y):
        spot = self._spot(x, y)
        self.set_cursor_from_name("pointer" if spot and spot[0] == "box" else "text")
        link = spot and spot[0] == "link"
        self.set_tooltip_text(tr("Ctrl+click to open") if link else None)
