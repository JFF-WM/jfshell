"""A capsule that fills up: the level of something, with an icon and a number."""

from typing import Callable, Tuple

from gi.repository import Adw, Graphene, Gtk, Pango  # pyright: ignore

from src.shared.i18n import tr



GLIDE_MS = 160


def split_level(percent: float, limit: float) -> Tuple[float, float]:
    """How much of the capsule is filled, and how much of it with what is over 100%."""
    fill = min(max(percent, 0) / 100, 1.0)
    if percent <= 100 or limit <= 100:
        return fill, 0.0
    return fill, min((percent - 100) / (limit - 100), 1.0)


class Fill(Gtk.Widget):
    """The left part of its room, in its CSS ``color``; it glides to a new size."""

    __gtype_name__ = "JFShellCapsuleFill"

    def __init__(self, css: str):
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self.add_css_class(css)
        self._part = 0.0
        self._glide = None

    def show_part(self, part: float, glide: bool) -> None:
        if self._glide is not None:
            self._glide.pause()
            self._glide = None
        if not glide or not self.get_mapped():
            self._set(part)
            return
        target = Adw.CallbackAnimationTarget.new(self._set)
        self._glide = Adw.TimedAnimation.new(self, self._part, part, GLIDE_MS, target)
        self._glide.play()

    def _set(self, part: float) -> None:
        self._part = part
        self.queue_draw()

    def do_snapshot(self, snapshot) -> None:
        width = self.get_width() * self._part
        if width > 0:
            room = Graphene.Rect().init(0, 0, width, self.get_height())
            snapshot.append_color(self.get_color(), room)


class LevelCapsule(Gtk.Overlay):
    """
    Args:
        on_set: Called with a percentage from 0 to 100 while it is dragged.
        on_icon: Called when the icon is clicked.
    """

    def __init__(self, on_set: Callable[[float], None], on_icon: Callable[[], None]):
        super().__init__()
        self.add_css_class("level-capsule")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self._on_set = on_set
        self._limit = 100.0
        self.dragging = False

        self._fill = Fill("level-fill")
        self._over = Fill("level-over")
        self.set_child(self._fill)
        self.add_overlay(self._over)

        self._icon = Gtk.Image(pixel_size=22)
        button = Gtk.Button(child=self._icon, valign=Gtk.Align.CENTER)
        button.add_css_class("level-icon")
        button.set_tooltip_text(tr("Mute or unmute"))
        button.set_cursor_from_name("pointer")
        button.connect("clicked", lambda _b: on_icon())
        self._name = Gtk.Label(xalign=0, hexpand=True)
        self._name.set_ellipsize(Pango.EllipsizeMode.END)
        self._name.add_css_class("level-name")
        self._number = Gtk.Label(xalign=1)
        self._number.add_css_class("level-number")
        line = Gtk.Box(spacing=8)
        for widget in (button, self._name, self._number):
            line.append(widget)
        self.add_overlay(line)
        self.set_measure_overlay(line, True)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_begin)
        drag.connect("drag-update", self._on_drag)
        drag.connect("drag-end", self._on_end)
        drag.connect("cancel", self._on_end)
        self.add_controller(drag)

    def show_level(self, percent, limit, muted, icon, name="", glide=True) -> None:
        self._limit = limit
        fill, over = split_level(percent, limit)
        self._fill.show_part(fill, glide)
        self._over.show_part(over, glide)
        (self.add_css_class if muted else self.remove_css_class)("muted")
        self._icon.set_from_icon_name(icon)
        self._name.set_label(name)
        self._number.set_label(f"{round(percent)}")

    def _on_begin(self, _gesture, x, y) -> None:
        pressed = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if pressed and pressed.get_ancestor(Gtk.Button):
            return  # the button's own click
        self._start = x
        self.dragging = True
        self._point(x)

    def _on_drag(self, _gesture, moved, _y) -> None:
        if self.dragging:
            self._point(self._start + moved)

    def _on_end(self, *_) -> None:
        self.dragging = False

    def _point(self, x) -> None:
        percent = min(max(x / max(self.get_width(), 1), 0), 1) * 100
        percent = min(percent, self._limit)
        self._fill.show_part(percent / 100, False)
        self._over.show_part(0, False)
        self._number.set_label(f"{round(percent)}")
        self._on_set(percent)
