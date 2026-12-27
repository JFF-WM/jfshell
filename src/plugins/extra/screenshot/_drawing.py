"""What is drawn on a screenshot, and the way back from it."""

import math
from typing import List, NamedTuple, Optional, Tuple

import cairo
import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # pyright: ignore

from ._model import Point, Rect, from_corners

ARROW, BOX, OVAL, PEN, MARKER = "arrow", "box", "oval", "pen", "marker"
TEXT, NUMBER, HIDE, CROP = "text", "number", "hide", "crop"
Colour = Tuple[float, float, float]
# Of the squares over what is hidden, in pixels
MOSAIC = 14


class Shape(NamedTuple):
    """``points`` are pixels of the picture; ``width`` is that of a line."""

    kind: str
    points: Tuple[Point, ...]
    colour: Colour
    width: float
    text: str = ""

    @property
    def is_seen(self) -> bool:
        """Whether it is more than a click."""
        if self.kind == TEXT:
            return bool(self.text.strip())
        if self.kind == NUMBER:
            return True
        (x, y), *others = self.points
        return any(math.hypot(px - x, py - y) > 3 for px, py in others)


class _State(NamedTuple):
    crop: Rect
    shapes: Tuple[Shape, ...]


class Document:
    """A picture with what was drawn on it. The picture itself never changes."""

    def __init__(self, picture: cairo.ImageSurface) -> None:
        self.picture = picture
        full = Rect(0, 0, picture.get_width(), picture.get_height())
        self._states: List[_State] = [_State(full, ())]
        self._now = 0
        self._kept = 0

    @property
    def crop(self) -> Rect:
        return self._states[self._now].crop

    @property
    def shapes(self) -> Tuple[Shape, ...]:
        return self._states[self._now].shapes

    @property
    def next_number(self) -> int:
        return 1 + sum(shape.kind == NUMBER for shape in self.shapes)

    @property
    def changed(self) -> bool:
        """Since ``keep``."""
        return self._now != self._kept

    def keep(self) -> None:
        self._kept = self._now

    def _put(self, state: _State) -> None:
        if self._kept > self._now:
            self._kept = -1
        del self._states[self._now + 1 :]
        self._states.append(state)
        self._now += 1

    def add(self, shape: Shape) -> None:
        self._put(_State(self.crop, self.shapes + (shape,)))

    def cut(self, rect: Rect) -> None:
        self._put(_State(rect, self.shapes))

    @property
    def can_undo(self) -> bool:
        return self._now > 0

    @property
    def can_redo(self) -> bool:
        return self._now < len(self._states) - 1

    def undo(self) -> None:
        self._now -= self.can_undo

    def redo(self) -> None:
        self._now += self.can_redo

    def flat(self) -> cairo.ImageSurface:
        """The whole picture with everything drawn on it."""
        flat = blank(self.picture.get_width(), self.picture.get_height())
        context = cairo.Context(flat)
        context.set_source_surface(self.picture)
        context.paint()
        for shape in self.shapes:
            draw(context, shape)
        return flat

    def result(self) -> cairo.ImageSurface:
        return cut_out(self.flat(), self.crop)


def blank(width: float, height: float) -> cairo.ImageSurface:
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, int(width), int(height))


def cut_out(surface: cairo.ImageSurface, rect: Rect) -> cairo.ImageSurface:
    piece = blank(rect.width, rect.height)
    context = cairo.Context(piece)
    context.set_source_surface(surface, -rect.x, -rect.y)
    context.paint()
    piece.flush()
    return piece


def draw(context: cairo.Context, shape: Shape) -> None:
    # What the last one left would be joined to this one.
    context.new_path()
    context.save()
    context.set_line_width(shape.width)
    context.set_line_cap(cairo.LINE_CAP_ROUND)
    context.set_line_join(cairo.LINE_JOIN_ROUND)
    context.set_source_rgb(*shape.colour)
    _DRAW[shape.kind](context, shape)
    context.restore()


def _arrow(context, shape):
    (x0, y0), (x1, y1) = shape.points[0], shape.points[-1]
    length = math.hypot(x1 - x0, y1 - y0)
    if not length:
        return
    angle = math.atan2(y1 - y0, x1 - x0)
    head = min(length, shape.width * 3 + 9)
    context.translate(x0, y0)
    context.rotate(angle)
    # Thin where it starts, a full head where it points.
    neck, half = length - head * 0.82, shape.width / 2
    context.move_to(0, -half * 0.35)
    context.line_to(neck, -half)
    context.line_to(length - head, -head * 0.55)
    context.line_to(length, 0)
    context.line_to(length - head, head * 0.55)
    context.line_to(neck, half)
    context.line_to(0, half * 0.35)
    context.close_path()
    context.fill_preserve()
    context.set_line_width(max(1.0, shape.width * 0.35))
    context.stroke()


def _rounded(context, rect, radius):
    radius = min(radius, rect.width / 2, rect.height / 2)
    context.new_sub_path()
    for x, y, start in (
        (rect.right - radius, rect.y + radius, -90),
        (rect.right - radius, rect.bottom - radius, 0),
        (rect.x + radius, rect.bottom - radius, 90),
        (rect.x + radius, rect.y + radius, 180),
    ):
        context.arc(x, y, radius, math.radians(start), math.radians(start + 90))
    context.close_path()


def _box(context, shape):
    rect = from_corners(shape.points[0], shape.points[-1])
    _rounded(context, rect, shape.width * 1.6)
    context.stroke()


def _oval(context, shape):
    rect = from_corners(shape.points[0], shape.points[-1])
    if not rect.width or not rect.height:
        return
    context.save()
    context.translate(rect.x + rect.width / 2, rect.y + rect.height / 2)
    context.scale(rect.width / 2, rect.height / 2)
    context.new_sub_path()
    context.arc(0, 0, 1, 0, math.tau)
    # Unscaled again, for a line that is as wide everywhere.
    context.restore()
    context.stroke()


def _line(context, points):
    context.move_to(*points[0])
    if len(points) < 3:
        context.line_to(*points[-1])
        return
    for (x, y), (after_x, after_y) in zip(points[1:], points[2:]):
        middle = (x + after_x) / 2, (y + after_y) / 2
        now = context.get_current_point()
        context.curve_to(
            now[0] + (x - now[0]) * 2 / 3,
            now[1] + (y - now[1]) * 2 / 3,
            middle[0] + (x - middle[0]) * 2 / 3,
            middle[1] + (y - middle[1]) * 2 / 3,
            *middle,
        )
    context.line_to(*points[-1])


def _pen(context, shape):
    _line(context, shape.points)
    context.stroke()


def _marker(context, shape):
    context.set_operator(cairo.OPERATOR_MULTIPLY)
    context.set_source_rgba(*shape.colour, 0.55)
    context.set_line_width(shape.width * 4)
    context.set_line_cap(cairo.LINE_CAP_BUTT)
    _line(context, shape.points)
    context.stroke()


def text_size(width: float) -> float:
    """Height of the letters, in pixels, that goes with a line."""
    return 12 + width * 3.4


def _layout(context, text, size):
    layout = PangoCairo.create_layout(context)
    font = Pango.FontDescription.from_string("Sans Bold")
    font.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(font)
    layout.set_text(text, -1)
    return layout


def _on(colour: Colour) -> Colour:
    """Black or white, what is read better on ``colour``."""
    red, green, blue = colour
    light = 0.299 * red + 0.587 * green + 0.114 * blue
    return (0.08, 0.08, 0.1) if light > 0.62 else (1, 1, 1)


def _text(context, shape):
    layout = _layout(context, shape.text, text_size(shape.width))
    context.move_to(*shape.points[0])
    PangoCairo.layout_path(context, layout)
    # An edge, so it can be read on anything.
    context.set_source_rgba(*_on(shape.colour), 0.85)
    context.set_line_width(max(2.0, text_size(shape.width) / 9))
    context.stroke_preserve()
    context.set_source_rgb(*shape.colour)
    context.fill()


def _number(context, shape):
    x, y = shape.points[0]
    size = text_size(shape.width)
    layout = _layout(context, shape.text, size * 0.82)
    _, ink = layout.get_pixel_extents()
    radius = max(size * 0.78, ink.width / 2 + size * 0.3)
    context.arc(x, y, radius, 0, math.tau)
    context.fill_preserve()
    context.set_source_rgba(1, 1, 1, 0.9)
    context.set_line_width(max(1.5, size / 14))
    context.stroke()
    context.set_source_rgb(*_on(shape.colour))
    context.move_to(x - ink.width / 2 - ink.x, y - ink.height / 2 - ink.y)
    PangoCairo.show_layout(context, layout)


def _hide(context, shape):
    """Squares of the middle colour of what is under them."""
    surface = context.get_target()
    full = Rect(0, 0, surface.get_width(), surface.get_height())
    rect = from_corners(shape.points[0], shape.points[-1]).within(full)
    if rect is None:
        return
    rect = rect.pixels(1, 1)
    columns = max(1, math.ceil(rect.width / MOSAIC))
    rows = max(1, math.ceil(rect.height / MOSAIC))
    surface.flush()
    small = blank(columns, rows)
    shrink = cairo.Context(small)
    shrink.scale(columns / rect.width, rows / rect.height)
    shrink.set_source_surface(surface, -rect.x, -rect.y)
    shrink.get_source().set_filter(cairo.FILTER_BEST)
    shrink.get_source().set_extend(cairo.EXTEND_PAD)
    shrink.paint()
    context.rectangle(*rect)
    context.clip()
    context.translate(rect.x, rect.y)
    context.scale(rect.width / columns, rect.height / rows)
    context.set_source_surface(small)
    context.get_source().set_filter(cairo.FILTER_NEAREST)
    context.paint()


_DRAW = {
    ARROW: _arrow,
    BOX: _box,
    OVAL: _oval,
    PEN: _pen,
    MARKER: _marker,
    TEXT: _text,
    NUMBER: _number,
    HIDE: _hide,
}


def surface_of(frame) -> cairo.ImageSurface:
    """The picture of a monitor, ready to be drawn on."""
    data = bytearray(frame.data)
    return cairo.ImageSurface.create_for_data(
        data, cairo.FORMAT_RGB24, frame.width, frame.height, frame.stride
    )


def open_picture(path: str) -> Optional[cairo.ImageSurface]:
    """Any picture GdkPixbuf reads, None when it does not."""
    from gi.repository import Gdk, GdkPixbuf, GLib  # pyright: ignore

    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
    except GLib.Error:
        return None
    texture = Gdk.Texture.new_for_pixbuf(pixbuf)
    downloader = Gdk.TextureDownloader.new(texture)
    downloader.set_format(Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
    pixels, stride = downloader.download_bytes()
    data = bytearray(pixels.get_data())
    return cairo.ImageSurface.create_for_data(
        data, cairo.FORMAT_ARGB32, texture.get_width(), texture.get_height(), stride
    )
