"""Choosing an area: every monitor stands still, dimmed, and what is chosen is bright."""

from typing import Any, Callable, Dict, List, Optional

from gi.repository import Gdk, GLib, Gsk, Gtk  # pyright: ignore

from src.shared.i18n import tr

from . import _frame as paint
from ._model import (
    SMALLEST,
    Point,
    Rect,
    clamp,
    dragged,
    from_corners,
    grip_at,
    place_bar,
    window_rects,
)
from ._screencopy import Frame

EDIT, WORDS, COPY, SAVE, DONE, CANCEL = (
    "edit",
    "words",
    "copy",
    "save",
    "done",
    "cancel",
)
CLICK_REACH = 4
# The magnifying glass: its size, and how many times bigger
GLASS, ZOOM = 132, 8


def texture_of(frame: Frame) -> Gdk.Texture:
    return Gdk.MemoryTexture.new(
        frame.width,
        frame.height,
        Gdk.MemoryFormat.B8G8R8X8,
        GLib.Bytes.new(frame.data),
        frame.stride,
    )


class _Screen(Gtk.Widget):
    """The frozen picture of one monitor."""

    __gtype_name__ = "JfshellScreenshotScreen"

    def __init__(self, frame: Frame, windows: List[Rect], on_changed) -> None:
        super().__init__(hexpand=True, vexpand=True)
        self.add_css_class("shot-screen")
        self.frame = frame
        self.texture = texture_of(frame)
        self.windows = windows
        self.rect: Optional[Rect] = None
        self.pointer = None
        self.dragging = False
        self._on_changed = on_changed

    @property
    def area(self) -> Rect:
        return Rect(0, 0, self.get_width(), self.get_height())

    @property
    def under(self) -> Rect:
        """What a click takes: the window under the pointer, or the monitor."""
        for rect in self.windows:
            if self.pointer and rect.holds(self.pointer):
                return rect
        return self.area

    def choose(self, rect: Optional[Rect]) -> None:
        self.rect = rect
        self.queue_draw()
        self._on_changed(self)

    def pixels(self) -> Rect:
        """The chosen part, in pixels of the picture."""
        area = self.area
        return self.rect.pixels(
            self.frame.width / area.width, self.frame.height / area.height
        )

    def do_snapshot(self, snapshot) -> None:
        area = self.area
        snapshot.append_texture(self.texture, paint.box(area))
        accent = self.get_color()
        if self.rect is not None:
            paint.dim_around(snapshot, self.rect, area)
            paint.frame(snapshot, self.rect, accent, not self.dragging)
        elif self.pointer is not None:
            paint.dim_around(snapshot, self.under, area)
            inside = self.under
            paint.border(snapshot, inside, 0, 3, accent)
        else:
            snapshot.append_color(paint.DIM, paint.box(area))
        if self.pointer is not None and (self.dragging or self.rect is None):
            self._glass(snapshot, area, accent)

    def _glass(self, snapshot, area: Rect, accent) -> None:
        """The pixels around the pointer, big enough to count."""
        x, y = self.pointer
        left = x + 24 if x + 24 + GLASS < area.right else x - 24 - GLASS
        top = y + 24 if y + 24 + GLASS < area.bottom else y - 24 - GLASS
        glass = Rect(left, top, GLASS, GLASS)
        centre = left + GLASS / 2, top + GLASS / 2
        snapshot.push_rounded_clip(paint.rounded(glass, GLASS / 2))
        snapshot.append_color(paint.rgba(0, 0, 0), paint.box(glass))
        big = (
            centre[0] - x * ZOOM,
            centre[1] - y * ZOOM,
            area.width * ZOOM,
            area.height * ZOOM,
        )
        snapshot.append_scaled_texture(
            self.texture, Gsk.ScalingFilter.NEAREST, paint.box(big)
        )
        for line in (
            (centre[0] - 0.5, top, 1, GLASS),
            (left, centre[1] - 0.5, GLASS, 1),
        ):
            snapshot.append_color(accent, paint.box(line))
        snapshot.pop()
        paint.border(snapshot, glass, GLASS / 2, 3, paint.WHITE)


def icon_button(
    icon: str, words: str, run, css: str = "", label: str = ""
) -> Gtk.Button:
    button = Gtk.Button(tooltip_text=words)
    image = Gtk.Image(icon_name=f"tabler-{icon}-symbolic", pixel_size=18)
    if label:
        line = Gtk.Box(spacing=7)
        line.append(image)
        line.append(Gtk.Label(label=label))
        button.set_child(line)
        button.add_css_class("shot-worded")
    else:
        button.set_child(image)
    for name in css.split():
        button.add_css_class(name)
    button.set_cursor_from_name("pointer")
    button.connect("clicked", lambda *_: run())
    return button


def divider() -> Gtk.Box:
    line = Gtk.Box()
    line.add_css_class("shot-divider")
    return line


class Selector:
    """Covers the monitors until something is chosen.

    Args:
        layer_shell: The Gtk4LayerShell module.
        frames: What each monitor shows, by its name.
        windows: The windows as the compositor IPC lists them, topmost first.
        areas: Where each monitor is, by its name.
        pointer: Where it is now; jff tells a new window only once it moves.
        can_read: Whether words can be read from a picture.
        on_done: Called once as ``on_done(action, frame, rect)`` with the part in
            pixels; both are None for ``cancel``.
    """

    def __init__(
        self,
        layer_shell: Any,
        frames: Dict[str, Frame],
        windows: Any,
        areas: Dict[str, Rect],
        pointer: Optional[Point],
        can_read: bool,
        on_done: Callable[[str, Optional[Frame], Optional[Rect]], None],
    ) -> None:
        self._layer_shell = layer_shell
        self._on_done = on_done
        self._can_read = can_read
        self._windows: List[Gtk.Window] = []
        self._screens: List[_Screen] = []
        self._bars: Dict[_Screen, Gtk.Widget] = {}
        self._sizes: Dict[_Screen, Gtk.Label] = {}
        self._hints: Dict[_Screen, Gtk.Widget] = {}
        self._grip = ""
        self._start = (0.0, 0.0)
        self._before: Optional[Rect] = None
        self._closed = False
        for monitor in Gdk.Display.get_default().get_monitors():
            name = monitor.get_connector()
            if name in frames and name in areas:
                area = areas[name]
                found = window_rects(windows, area)
                screen = _Screen(frames[name], found, self._on_changed)
                if pointer and area.holds(pointer):
                    screen.pointer = pointer[0] - area.x, pointer[1] - area.y
                self._cover(monitor, screen)

    @property
    def is_open(self) -> bool:
        return bool(self._windows) and not self._closed

    def _cover(self, monitor, screen: _Screen) -> None:
        shell = self._layer_shell
        window = Gtk.Window()
        window.add_css_class("shot-cover")
        shell.init_for_window(window)
        shell.set_namespace(window, "JFShell-Screenshot")
        shell.set_layer(window, shell.Layer.OVERLAY)
        shell.set_monitor(window, monitor)
        for edge in ("TOP", "BOTTOM", "LEFT", "RIGHT"):
            shell.set_anchor(window, getattr(shell.Edge, edge), True)
        shell.set_exclusive_zone(window, -1)
        shell.set_keyboard_mode(window, shell.KeyboardMode.EXCLUSIVE)

        overlay = Gtk.Overlay(child=screen)
        size = Gtk.Label(halign=Gtk.Align.START, valign=Gtk.Align.START, visible=False)
        size.add_css_class("shot-size")
        size.set_can_target(False)
        overlay.add_overlay(size)
        hint = self._build_hint()
        overlay.add_overlay(hint)
        bar = self._build_bar()
        overlay.add_overlay(bar)
        self._sizes[screen], self._hints[screen], self._bars[screen] = size, hint, bar
        window.set_child(overlay)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: self._on_motion(screen, x, y))
        motion.connect("leave", lambda *_: self._on_leave(screen))
        screen.add_controller(motion)
        drag = Gtk.GestureDrag(button=1)
        drag.connect("drag-begin", lambda _g, x, y: self._on_press(screen, x, y))
        drag.connect("drag-update", lambda _g, x, y: self._on_drag(screen, x, y))
        drag.connect("drag-end", lambda _g, x, y: self._on_release(screen, x, y))
        screen.add_controller(drag)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._on_click, screen)
        screen.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        window.add_controller(keys)
        screen.set_cursor_from_name("crosshair")
        # Its monitor was unplugged
        window.connect("close-request", lambda *_: self._finish(CANCEL))
        self._windows.append(window)
        self._screens.append(screen)
        window.present()

    def _build_hint(self) -> Gtk.Widget:
        hint = Gtk.Box(spacing=14, halign=Gtk.Align.CENTER, valign=Gtk.Align.START)
        hint.add_css_class("shot-pill")
        hint.add_css_class("shot-hint")
        hint.set_can_target(False)
        for icon, words in (
            ("crop", tr("Drag to choose an area")),
            ("app-window", tr("Click to take a window")),
            ("x", tr("Esc cancels")),
        ):
            line = Gtk.Box(spacing=7)
            line.append(Gtk.Image(icon_name=f"tabler-{icon}-symbolic", pixel_size=16))
            line.append(Gtk.Label(label=words))
            hint.append(line)
        return hint

    def _build_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(spacing=4, halign=Gtk.Align.START, valign=Gtk.Align.START)
        bar.add_css_class("shot-pill")
        bar.set_visible(False)

        def add(icon, words, action, label="", css=""):
            run = lambda: self._finish(action)
            bar.append(icon_button(icon, words, run, css, label))

        add("pencil", tr("Draw on it (E)"), EDIT, tr("Edit"))
        if self._can_read:
            add("text-scan-2", tr("Copy the words in it (T)"), WORDS, tr("Text"))
        bar.append(divider())
        add("device-floppy", tr("Save as a file (Ctrl+S)"), SAVE, tr("Save"))
        add("copy", tr("Copy the picture (Ctrl+C)"), COPY, tr("Copy"), "shot-go")
        bar.append(divider())
        add("x", tr("Close"), CANCEL)
        return bar

    # The pointer

    def _on_motion(self, screen: _Screen, x: float, y: float) -> None:
        if not screen.dragging:
            screen.pointer = (x, y)
            grip = grip_at(screen.rect, (x, y)) if screen.rect else ""
            screen.set_cursor_from_name(paint.CURSORS.get(grip, "crosshair"))
            if screen.rect is None:
                screen.queue_draw()

    def _on_leave(self, screen: _Screen) -> None:
        if not screen.dragging:
            screen.pointer = None
            screen.queue_draw()

    def _on_press(self, screen: _Screen, x: float, y: float) -> None:
        for other in self._screens:
            if other is not screen and other.rect is not None:
                other.choose(None)
        self._start = screen.pointer = (x, y)
        self._before = screen.rect
        self._grip = grip_at(screen.rect, (x, y)) if screen.rect else ""
        screen.dragging = True

    def _on_drag(self, screen: _Screen, by_x: float, by_y: float) -> None:
        if not screen.dragging:
            return
        x, y = self._start
        screen.pointer = clamp((x + by_x, y + by_y), screen.area)
        if self._grip:
            screen.choose(dragged(self._before, self._grip, (by_x, by_y), screen.area))
        elif max(abs(by_x), abs(by_y)) > CLICK_REACH or screen.rect is not self._before:
            screen.choose(from_corners(self._start, screen.pointer))

    def _on_release(self, screen: _Screen, by_x: float, by_y: float) -> None:
        if not screen.dragging:
            return
        screen.dragging = False
        moved = max(abs(by_x), abs(by_y)) > CLICK_REACH
        rect = screen.rect
        if not self._grip and not moved:
            # Beside a selection a click gives it up, otherwise it takes a window.
            rect = None if self._before is not None else screen.under
        elif rect is not None and min(rect.width, rect.height) < SMALLEST:
            rect = self._before
        screen.choose(rect)

    def _on_click(self, click, times: int, _x, _y, screen: _Screen) -> None:
        if click.get_current_button() == 3:
            self._finish(CANCEL)
        elif times == 2 and screen.rect is not None and self._grip == "move":
            self._finish(DONE)

    def _on_changed(self, screen: _Screen) -> None:
        rect, size, bar = screen.rect, self._sizes[screen], self._bars[screen]
        for hint in self._hints.values():
            hint.set_visible(rect is None and not screen.dragging)
        size.set_visible(rect is not None)
        bar.set_visible(rect is not None and not screen.dragging)
        if rect is None or rect.width < 1 or rect.height < 1:
            return
        pixels = screen.pixels()
        size.set_label(f"{pixels.width} × {pixels.height}")
        size.set_margin_start(max(0, round(rect.x)))
        above = rect.y - 34
        size.set_margin_top(round(above if above > 4 else rect.y + 10))
        if bar.get_visible():
            natural = bar.get_preferred_size()[1]
            # Its margins count in its size.
            width = natural.width - bar.get_margin_start()
            height = natural.height - bar.get_margin_top()
            x, y = place_bar(rect, (width, height), screen.area)
            bar.set_margin_start(max(0, x))
            bar.set_margin_top(max(0, y))

    # Its end

    def _on_key(self, _controller, key, _code, state) -> bool:
        control = state & Gdk.ModifierType.CONTROL_MASK
        letter = Gdk.keyval_to_lower(key)
        if key == Gdk.KEY_Escape:
            chosen = next((s for s in self._screens if s.rect is not None), None)
            if chosen is None:
                self._finish(CANCEL)
            else:
                chosen.dragging = False
                chosen.choose(None)
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._finish(DONE)
        elif control and letter == Gdk.KEY_c:
            self._finish(COPY)
        elif control and letter == Gdk.KEY_s:
            self._finish(SAVE)
        elif not control and letter == Gdk.KEY_e:
            self._finish(EDIT)
        elif not control and letter == Gdk.KEY_t and self._can_read:
            self._finish(WORDS)
        else:
            return False
        return True

    def _finish(self, action: str) -> None:
        if self._closed:
            return
        screen = next((s for s in self._screens if s.rect is not None), None)
        if action != CANCEL and screen is None:
            # Without a selection, what a click would take.
            screen = next((s for s in self._screens if s.pointer is not None), None)
            if screen is None:
                return
            screen.rect = screen.under
        frame, pixels = None, None
        if action != CANCEL:
            frame, pixels = screen.frame, screen.pixels()
        self.close()
        self._on_done(action, frame, pixels)

    def close(self) -> None:
        self._closed = True
        for window in self._windows:
            window.destroy()
        self._windows = []


class Countdown:
    """The seconds that are left, at the top of the screen. It takes no clicks and no
    keys, so a menu can be opened meanwhile."""

    def __init__(self, layer_shell: Any, seconds: int, on_over: Callable[[], None]):
        self._left = seconds
        self._on_over = on_over
        self._label = Gtk.Label(label=str(seconds))
        pill = Gtk.Box(spacing=9)
        pill.add_css_class("shot-pill")
        pill.add_css_class("shot-countdown")
        pill.append(Gtk.Image(icon_name="tabler-screenshot-symbolic", pixel_size=20))
        pill.append(self._label)
        self._window = window = Gtk.Window(child=pill)
        window.add_css_class("shot-cover")
        layer_shell.init_for_window(window)
        layer_shell.set_namespace(window, "JFShell-Screenshot-Countdown")
        layer_shell.set_layer(window, layer_shell.Layer.OVERLAY)
        layer_shell.set_anchor(window, layer_shell.Edge.TOP, True)
        layer_shell.set_margin(window, layer_shell.Edge.TOP, 40)
        window.connect("map", self._let_clicks_through)
        window.present()
        self._timer = GLib.timeout_add_seconds(1, self._on_second)

    @staticmethod
    def _let_clicks_through(window) -> None:
        import cairo

        window.get_surface().set_input_region(cairo.Region())

    def _on_second(self) -> bool:
        self._left -= 1
        if self._left > 0:
            self._label.set_label(str(self._left))
            return GLib.SOURCE_CONTINUE
        self._timer = 0
        self.close()
        self._on_over()
        return GLib.SOURCE_REMOVE

    def close(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._window is not None:
            self._window.destroy()
            self._window = None
