"""The little window that shows which entry a shortcut is on."""

from gi.repository import Gtk, Pango  # pyright: ignore

from . import _clipboard_helpers as clips
from ._clipboard_rows import ICONS, swatch, tabler

WIDTH = 380
# More entries than this scroll past the marked one.
ROWS = 6


def visible(count: int, current: int, rows: int = ROWS) -> range:
    """The entries that are shown: ``current`` in the middle where there is room."""
    first = max(0, min(current - rows // 2, count - rows))
    return range(first, min(count, first + rows))


class CycleStrip(Gtk.Window):
    """Takes no keyboard: the app keeps it."""

    def __init__(self, layer_shell):
        super().__init__(resizable=False)
        self.add_css_class("clipboard-cycle")
        layer_shell.init_for_window(self)
        layer_shell.set_namespace(self, "jfshell-clipboard-cycle")
        layer_shell.set_layer(self, layer_shell.Layer.OVERLAY)
        layer_shell.set_anchor(self, layer_shell.Edge.BOTTOM, True)
        layer_shell.set_keyboard_mode(self, layer_shell.KeyboardMode.NONE)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.box.add_css_class("clipboard-cycle-box")
        self.box.set_size_request(WIDTH, -1)
        self.set_child(self.box)

    def show_place(self, entries, current):
        while (child := self.box.get_first_child()) is not None:
            self.box.remove(child)
        place = Gtk.Label(label=f"{current + 1} of {len(entries)}", xalign=0)
        place.add_css_class("clipboard-cycle-place")
        self.box.append(place)
        for at in visible(len(entries), current):
            self.box.append(self._row(entries[at], at == current))
        # Not present(): it asks for the keyboard, and waits for the answer.
        self.set_visible(True)

    @staticmethod
    def _row(clip, is_current):
        row = Gtk.Box(spacing=10)
        row.add_css_class("clipboard-cycle-row")
        if is_current:
            row.add_css_class("current")
        color = clips.parse_color(clip.content) if clip.kind == clips.COLOR else None
        row.append(swatch(color, 16) if color else tabler(ICONS.get(clip.kind, "file-text"), 16))
        label = Gtk.Label(label=clips.title_of(clip, 80), xalign=0, hexpand=True)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        row.append(label)
        return row
