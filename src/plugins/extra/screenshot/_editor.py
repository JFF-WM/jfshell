"""The window of a screenshot: drawing on it, and what to do with it."""

import os
from typing import Any, Callable, List, Optional

from gi.repository import Gdk, GLib, Gsk, Gtk, Pango  # pyright: ignore

from src.shared.i18n import tr

from . import _drawing as drawing
from . import _frame as paint
from ._drawing import Document, Shape
from ._model import Point, Rect, clamp, dragged, from_corners, grip_at
from ._select import divider, icon_button

TOOLS = (
    (drawing.ARROW, "arrow-up-right", tr("Arrow"), "a"),
    (drawing.BOX, "square", tr("Box"), "b"),
    (drawing.OVAL, "circle", tr("Oval"), "o"),
    (drawing.PEN, "pencil", tr("Pen"), "p"),
    (drawing.MARKER, "highlight", tr("Marker"), "m"),
    (drawing.TEXT, "typography", tr("Text"), "t"),
    (drawing.NUMBER, "circle-number-1", tr("Step number"), "n"),
    (drawing.HIDE, "blur", tr("Hide"), "h"),
    (drawing.CROP, "crop", tr("Crop"), "c"),
)
COLOURS = (
    ("#ff3b4e", tr("Red")),
    ("#ffb020", tr("Amber")),
    ("#2fbf71", tr("Green")),
    ("#3b82f6", tr("Blue")),
    ("#a855f7", tr("Purple")),
    ("#ffffff", tr("White")),
    ("#16181d", tr("Black")),
)
WIDTHS = ((3, tr("Thin")), (6, tr("Medium")), (11, tr("Thick")))
EDGE = 28
MESSAGE_MS = 2600


def _texture(surface) -> Gdk.Texture:
    surface.flush()
    return Gdk.MemoryTexture.new(
        surface.get_width(),
        surface.get_height(),
        Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        GLib.Bytes.new(bytes(surface.get_data())),
        surface.get_stride(),
    )


class Canvas(Gtk.Widget):
    """The picture, as big as it fits, and the pointer that draws on it."""

    __gtype_name__ = "JfshellScreenshotCanvas"

    def __init__(self, document: Document, on_changed: Callable[[], None]) -> None:
        super().__init__(hexpand=True, vexpand=True)
        self.add_css_class("shot-canvas")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.document = document
        self.tool = drawing.ARROW
        self.colour = (1.0, 0.23, 0.3)
        self.line = 6
        self.on_text: Callable[[Point], None] = lambda _point: None
        # What the crop tool holds, in pixels of the picture
        self.cutting: Optional[Rect] = None
        self._on_changed = on_changed
        self._flat = None
        self._texture: Optional[Gdk.Texture] = None
        self._points: List[Point] = []
        self._start: Point = (0, 0)
        self._grip, self._before = "", None
        drag = Gtk.GestureDrag(button=1)
        drag.connect("drag-begin", self._on_press)
        drag.connect("drag-update", self._on_drag)
        drag.connect("drag-end", self._on_release)
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)
        self.refresh()

    # Where the picture is

    @property
    def zoom(self) -> float:
        """How big a pixel of the picture is here; never bigger than it was."""
        crop, scale = self.document.crop, max(1, self.get_scale_factor())
        room_x = max(1, self.get_width() - 2 * EDGE)
        room_y = max(1, self.get_height() - 2 * EDGE)
        return min(room_x / crop.width, room_y / crop.height, 1 / scale)

    @property
    def _corner(self) -> Point:
        crop, zoom = self.document.crop, self.zoom
        return (
            (self.get_width() - crop.width * zoom) / 2,
            (self.get_height() - crop.height * zoom) / 2,
        )

    def to_picture(self, x: float, y: float) -> Point:
        (left, top), crop, zoom = self._corner, self.document.crop, self.zoom
        return (x - left) / zoom + crop.x, (y - top) / zoom + crop.y

    def to_widget(self, x: float, y: float) -> Point:
        (left, top), crop, zoom = self._corner, self.document.crop, self.zoom
        return (x - crop.x) * zoom + left, (y - crop.y) * zoom + top

    # Drawing

    def _shape(self) -> Shape:
        points = self._points
        if self.tool not in (drawing.PEN, drawing.MARKER):
            points = [points[0], points[-1]]
        return Shape(self.tool, tuple(points), self.colour, self.line)

    def refresh(self) -> None:
        """After the document changed."""
        self._flat = self.document.flat()
        self._show()

    def _show(self) -> None:
        surface = self._flat
        if self._points and self.tool != drawing.CROP:
            import cairo

            surface = drawing.cut_out(
                self._flat, Rect(0, 0, self._flat.get_width(), self._flat.get_height())
            )
            drawing.draw(cairo.Context(surface), self._shape())
        self._texture = _texture(surface)
        self.queue_draw()

    def do_snapshot(self, snapshot) -> None:
        crop, zoom = self.document.crop, self.zoom
        left, top = self._corner
        shown = Rect(left, top, crop.width * zoom, crop.height * zoom)
        snapshot.append_outset_shadow(
            paint.rounded(shown, 6), paint.rgba(0, 0, 0, 0.45), 0, 8, 0, 26
        )
        snapshot.push_rounded_clip(paint.rounded(shown, 6))
        whole = (
            left - crop.x * zoom,
            top - crop.y * zoom,
            self._texture.get_width() * zoom,
            self._texture.get_height() * zoom,
        )
        snapshot.append_scaled_texture(
            self._texture, Gsk.ScalingFilter.TRILINEAR, paint.box(whole)
        )
        snapshot.pop()
        if self.cutting is not None:
            x, y = self.to_widget(self.cutting.x, self.cutting.y)
            held = Rect(x, y, self.cutting.width * zoom, self.cutting.height * zoom)
            paint.dim_around(snapshot, held, shown)
            paint.frame(snapshot, held, self.get_color())

    # The pointer

    def choose(self, tool: str) -> None:
        self.tool = tool
        self.cutting = self.document.crop if tool == drawing.CROP else None
        self.set_cursor_from_name("text" if tool == drawing.TEXT else "crosshair")
        self.queue_draw()

    def _on_motion(self, _controller, x, y) -> None:
        if self.cutting is not None and not self._points:
            grip = grip_at(self.cutting, self.to_picture(x, y), 12 / self.zoom)
            self.set_cursor_from_name(paint.CURSORS.get(grip, "crosshair"))

    def _on_press(self, _gesture, x, y) -> None:
        self.grab_focus()
        point = self.to_picture(x, y)
        if self.tool == drawing.TEXT:
            self.on_text(clamp(point, self.document.crop))
            return
        self._start = (x, y)
        self._points = [point]
        if self.tool == drawing.CROP:
            self._before = self.cutting
            self._grip = grip_at(self.cutting, point, 12 / self.zoom)

    def _on_drag(self, _gesture, by_x, by_y) -> None:
        if not self._points:
            return
        point = self.to_picture(self._start[0] + by_x, self._start[1] + by_y)
        if self.tool == drawing.CROP:
            by = by_x / self.zoom, by_y / self.zoom
            crop = self.document.crop
            if self._grip:
                rect = dragged(self._before, self._grip, by, crop)
            else:
                rect = from_corners(clamp(self._points[0], crop), clamp(point, crop))
            if rect.width >= 8 and rect.height >= 8:
                self.cutting = rect
            self.queue_draw()
        elif self.tool != drawing.NUMBER:
            self._points.append(point)
            self._show()

    def _on_release(self, *_) -> None:
        if not self._points:
            return
        shape, self._points = self._shape(), []
        if self.tool == drawing.CROP:
            self._on_changed()
            return
        if self.tool == drawing.NUMBER:
            shape = shape._replace(text=str(self.document.next_number))
        self.put(shape)

    def put(self, shape: Shape) -> None:
        if shape.is_seen:
            self.document.add(shape)
        self.refresh()
        self._on_changed()

    def cut(self) -> None:
        if self.cutting is None:
            return
        rect = self.cutting.within(self.document.crop)
        rect = rect and rect.pixels(1, 1)
        if rect and rect != self.document.crop:
            self.document.cut(rect)
        self.cutting = self.document.crop
        self.refresh()
        self._on_changed()


class Editor:
    """What the user asks for goes to ``on_action(name, editor)``: ``copy``, ``save``,
    ``words``, ``note`` and ``closed``.

    Args:
        picture: A cairo surface.
        saved: The file it came from, "" for a new one.
        extras: The names among ``words`` and ``note`` that can be offered.
    """

    def __init__(
        self,
        picture: Any,
        saved: str,
        extras: Any,
        on_action: Callable[[str, Any], None],
    ) -> None:
        self.document = Document(picture)
        self.path = saved
        self._on_action = on_action
        self._warned = False
        self._new = not saved
        self._message = 0
        self._entry: Optional[Gtk.Entry] = None
        self._at: Point = (0, 0)

        self.window = window = Gtk.Window(title=tr("Screenshot"))
        window.set_name("jfshell-screenshot")
        window.set_default_size(*self._first_size())
        # No bar of its own: the row at the top moves the window.
        window.set_titlebar(Gtk.Box(visible=False))
        window.connect("close-request", self._on_close)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        window.add_controller(keys)

        self.canvas = Canvas(self.document, self._refresh)
        self.canvas.set_focusable(True)
        # Room for the tools
        self.canvas.set_size_request(780, 320)
        self.canvas.on_text = self._open_entry
        self.stage = Gtk.Overlay(child=self.canvas)
        self.stage.add_overlay(self._build_tools())
        self.message = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.START)
        self.message.add_css_class("shot-pill")
        self.message.add_css_class("shot-message")
        self.message.set_can_target(False)
        self.message.set_visible(False)
        self.stage.add_overlay(self.message)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self._build_head(extras))
        page.append(self.stage)
        window.set_child(page)
        self._choose(drawing.ARROW)
        self._pick_colour(COLOURS[0][0])
        self._pick_width(WIDTHS[1][0])
        self._refresh()
        window.present()
        self.canvas.grab_focus()

    def _first_size(self):
        """Around the picture, inside of the smallest monitor."""
        areas = [m.get_geometry() for m in Gdk.Display.get_default().get_monitors()]
        room_x = min((a.width for a in areas), default=1280) * 0.8
        room_y = min((a.height for a in areas), default=800) * 0.82
        picture = self.document.picture
        return (
            round(max(min(860, room_x), min(room_x, picture.get_width() + 2 * EDGE))),
            round(max(min(560, room_y), min(room_y, picture.get_height() + 190))),
        )

    # Its parts

    def _build_head(self, extras) -> Gtk.Widget:
        head = Gtk.Box(spacing=6)
        head.add_css_class("shot-head")
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        words.set_valign(Gtk.Align.CENTER)
        self.title = Gtk.Label(xalign=0)
        self.title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.title.add_css_class("shot-title")
        self.size = Gtk.Label(xalign=0)
        self.size.add_css_class("shot-dim")
        words.append(self.title)
        words.append(self.size)
        head.append(words)

        def add(icon, words, action, label="", css="shot-plain"):
            run = lambda: self._do(action)
            head.append(icon_button(icon, words, run, css, label))

        if "words" in extras:
            add("text-scan-2", tr("Copy the words in it"), "words")
        if "note" in extras:
            add("note", tr("Put it in a note"), "note")
        add("device-floppy", tr("Save as a file (Ctrl+S)"), "save", tr("Save"))
        add("copy", tr("Copy the picture (Ctrl+C)"), "copy", tr("Copy"), "shot-go")
        close = icon_button(
            "x", tr("Close"), self.window.close, "shot-plain shot-close"
        )
        head.append(close)
        return Gtk.WindowHandle(child=head)

    def _build_tools(self) -> Gtk.Widget:
        pill = Gtk.Box(spacing=3, halign=Gtk.Align.CENTER, valign=Gtk.Align.END)
        pill.add_css_class("shot-pill")
        pill.add_css_class("shot-tools")
        self.tools = {}
        for tool, icon, words, key in TOOLS:
            button = icon_button(
                icon, f"{words} ({key.upper()})", lambda tool=tool: self._choose(tool)
            )
            self.tools[tool] = button
            pill.append(button)
        self.crop_button = icon_button(
            "check", tr("Cut it (Enter)"), self.canvas.cut, "shot-go", tr("Cut")
        )
        pill.append(self.crop_button)
        self.styles = Gtk.Box(spacing=3)
        self.styles.append(divider())
        self.colours = {}
        for value, words in COLOURS:
            dot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            dot.add_css_class("shot-dot")
            dot.add_css_class("shot-colour-" + value[1:])
            button = Gtk.Button(child=dot, tooltip_text=words)
            button.add_css_class("shot-colour")
            button.set_cursor_from_name("pointer")
            button.connect("clicked", lambda _b, value=value: self._pick_colour(value))
            self.colours[value] = button
            self.styles.append(button)
        self.styles.append(divider())
        self.widths = {}
        for value, words in WIDTHS:
            dot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            dot.add_css_class("shot-width")
            dot.set_size_request(value + 2, value + 2)
            button = Gtk.Button(child=dot, tooltip_text=words)
            button.set_cursor_from_name("pointer")
            button.connect("clicked", lambda _b, value=value: self._pick_width(value))
            self.widths[value] = button
            self.styles.append(button)
        pill.append(self.styles)
        pill.append(divider())
        self.undo = icon_button("arrow-back-up", tr("Undo (Ctrl+Z)"), self._undo)
        self.redo = icon_button(
            "arrow-forward-up", tr("Redo (Ctrl+Shift+Z)"), self._redo
        )
        pill.append(self.undo)
        pill.append(self.redo)
        return pill

    def _refresh(self) -> None:
        self._warned = False
        crop = self.document.crop
        self.title.set_label(
            os.path.basename(self.path) if self.path else tr("New screenshot")
        )
        self.size.set_label(f"{crop.width:.0f} × {crop.height:.0f}")
        self.undo.set_sensitive(self.document.can_undo)
        self.redo.set_sensitive(self.document.can_redo)

    def say(self, words: str) -> None:
        """For a moment, over the picture."""
        if self._message:
            GLib.source_remove(self._message)
        self.message.set_label(words)
        self.message.set_visible(True)

        def hide():
            self._message = 0
            self.message.set_visible(False)
            return GLib.SOURCE_REMOVE

        self._message = GLib.timeout_add(MESSAGE_MS, hide)

    # The tools

    @staticmethod
    def _mark(buttons, chosen) -> None:
        for name, button in buttons.items():
            (button.add_css_class if name == chosen else button.remove_css_class)("on")

    def _choose(self, tool: str) -> None:
        self._close_entry()
        self.canvas.choose(tool)
        self._mark(self.tools, tool)
        self.crop_button.set_visible(tool == drawing.CROP)
        self.styles.set_visible(tool not in (drawing.CROP, drawing.HIDE))

    def _pick_colour(self, value: str) -> None:
        numbers = (int(value[at : at + 2], 16) / 255 for at in (1, 3, 5))
        self.canvas.colour = tuple(numbers)
        self._mark(self.colours, value)

    def _pick_width(self, value: int) -> None:
        self.canvas.line = value
        self._mark(self.widths, value)

    def _undo(self) -> None:
        self._close_entry()
        self.document.undo()
        self._changed()

    def _redo(self) -> None:
        self.document.redo()
        self._changed()

    def _changed(self) -> None:
        if self.canvas.cutting is not None:
            self.canvas.cutting = self.document.crop
        self.canvas.refresh()
        self._refresh()

    # Text

    def _open_entry(self, point: Point) -> None:
        self._close_entry()
        self._at = point
        entry = Gtk.Entry(halign=Gtk.Align.START, valign=Gtk.Align.START)
        entry.add_css_class("shot-entry")
        entry.set_placeholder_text(tr("Text"))
        size = drawing.text_size(self.canvas.line) * self.canvas.zoom
        font = Pango.AttrList()
        font.insert(Pango.attr_size_new_absolute(round(max(11, size) * Pango.SCALE)))
        entry.set_attributes(font)
        x, y = self.canvas.to_widget(*point)
        entry.set_margin_start(max(0, round(x) - 9))
        entry.set_margin_top(max(0, round(y) - 5))
        entry.connect("activate", lambda *_: self._close_entry())
        self._entry = entry
        self.stage.add_overlay(entry)
        entry.grab_focus()

    def _close_entry(self, keep: bool = True) -> None:
        if self._entry is None:
            return
        entry, self._entry = self._entry, None
        text = entry.get_text()
        self.stage.remove_overlay(entry)
        self.canvas.grab_focus()
        if keep:
            canvas = self.canvas
            canvas.put(
                Shape(drawing.TEXT, (self._at,), canvas.colour, canvas.line, text)
            )

    # What to do with it

    def _do(self, action: str) -> None:
        self._close_entry()
        self._on_action(action, self)

    def kept(self, path: str = "") -> None:
        """It was copied, or saved as ``path``: closing loses nothing."""
        self._new = False
        self.document.keep()
        if path:
            self.path = path
        self._refresh()

    def _on_key(self, _controller, key, _code, state) -> bool:
        control = state & Gdk.ModifierType.CONTROL_MASK
        letter = Gdk.keyval_to_lower(key)
        if self._entry is not None and not (control and letter == Gdk.KEY_s):
            if key == Gdk.KEY_Escape:
                self._close_entry(keep=False)
                return True
            return False
        if control:
            again = state & Gdk.ModifierType.SHIFT_MASK
            run = {
                Gdk.KEY_z: self._redo if again else self._undo,
                Gdk.KEY_y: self._redo,
                Gdk.KEY_c: lambda: self._do("copy"),
                Gdk.KEY_s: lambda: self._do("save"),
                Gdk.KEY_w: self.window.close,
            }.get(letter)
        elif key == Gdk.KEY_Escape:
            run = self.window.close
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.canvas.cutting:
            run = self.canvas.cut
        else:
            tool = next((t for t, _, _, k in TOOLS if letter == ord(k)), None)
            run = (lambda: self._choose(tool)) if tool else None
        if run is None:
            return False
        run()
        return True

    def _on_close(self, *_) -> bool:
        self._close_entry()
        if (self._new or self.document.changed) and not self._warned:
            self._warned = True
            self.say(tr("It is not saved. Close again to throw it away."))
            return True
        if self._message:
            GLib.source_remove(self._message)
            self._message = 0
        self._on_action("closed", self)
        return False
