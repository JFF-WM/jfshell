"""The bright part of a dimmed picture, with its grips. Drawn by the GPU."""

from gi.repository import Gdk, Graphene, Gsk  # pyright: ignore

from ._model import Rect

CURSORS = {
    "n": "n-resize",
    "s": "s-resize",
    "w": "w-resize",
    "e": "e-resize",
    "nw": "nw-resize",
    "ne": "ne-resize",
    "sw": "sw-resize",
    "se": "se-resize",
    "move": "move",
}
GRIP_SIZE = 10


def rgba(red, green, blue, alpha=1.0) -> Gdk.RGBA:
    colour = Gdk.RGBA()
    colour.red, colour.green, colour.blue, colour.alpha = red, green, blue, alpha
    return colour


DIM = rgba(0.03, 0.04, 0.06, 0.55)
WHITE = rgba(1, 1, 1)
SHADE = rgba(0, 0, 0, 0.35)


def box(rect) -> Graphene.Rect:
    return Graphene.Rect().init(*rect)


def rounded(rect, radius) -> Gsk.RoundedRect:
    shape = Gsk.RoundedRect()
    shape.init_from_rect(box(rect), radius)
    return shape


def border(snapshot, rect, radius, width, colour) -> None:
    snapshot.append_border(rounded(rect, radius), [width] * 4, [colour] * 4)


def dim_around(snapshot, rect: Rect, area: Rect) -> None:
    for part in (
        (area.x, area.y, area.width, rect.y - area.y),
        (area.x, rect.bottom, area.width, area.bottom - rect.bottom),
        (area.x, rect.y, rect.x - area.x, rect.height),
        (rect.right, rect.y, area.right - rect.right, rect.height),
    ):
        if part[2] > 0 and part[3] > 0:
            snapshot.append_color(DIM, box(part))


def frame(snapshot, rect: Rect, accent, grips: bool = True) -> None:
    outside = Rect(rect.x - 2, rect.y - 2, rect.width + 4, rect.height + 4)
    border(snapshot, outside, 0, 2, accent)
    if not grips:
        return
    middle_x, middle_y = rect.x + rect.width / 2, rect.y + rect.height / 2
    spots = [
        (x, y)
        for x in (rect.x - 1, rect.right + 1)
        for y in (rect.y - 1, rect.bottom + 1)
    ]
    if rect.width > 60:
        spots += [(middle_x, rect.y - 1), (middle_x, rect.bottom + 1)]
    if rect.height > 60:
        spots += [(rect.x - 1, middle_y), (rect.right + 1, middle_y)]
    half = GRIP_SIZE / 2
    for x, y in spots:
        spot = (x - half, y - half, GRIP_SIZE, GRIP_SIZE)
        snapshot.push_rounded_clip(rounded(spot, half))
        snapshot.append_color(WHITE, box(spot))
        snapshot.pop()
        border(snapshot, spot, half, 2, accent)
