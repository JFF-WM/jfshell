"""Tray icons of one grey tone, drawn in the text colour like the panel's own.

Many apps send a white icon made for dark panels, which a light panel hides.
"""

from typing import Any, Optional

from gi.repository import Gdk, GLib, Gsk, Graphene, Gtk

# Of 255: how far the channels of a pixel, and the tones of an icon, may differ.
_GREY = 24
_SAME_TONE = 30
_SEEN = 32  # fainter pixels do not count


def is_one_grey(rgba: bytes) -> bool:
    """Whether the pixels (R, G, B, A) are all about the same grey, white or black."""
    total = weight = squares = 0
    for i in range(0, len(rgba) - 3, 4):
        red, green, blue, alpha = rgba[i : i + 4]
        if alpha < _SEEN:
            continue
        # Faint edges lose their exact colour, so they may differ more.
        if (max(red, green, blue) - min(red, green, blue)) * alpha > _GREY * 255:
            return False
        weight += alpha
        total += alpha * green
        squares += alpha * green * green
    if not weight:
        return False
    mean = total / weight
    return squares / weight - mean * mean <= _SAME_TONE**2


def shape_of(pixbuf: Any) -> Optional[Gdk.Texture]:
    """The picture as a shape to fill, None when it has colours or no gaps."""
    if not pixbuf.get_has_alpha():
        return None
    width, height, stride = (
        pixbuf.get_width(),
        pixbuf.get_height(),
        pixbuf.get_rowstride(),
    )
    data = pixbuf.get_pixels()
    rgba = b"".join(data[y * stride : y * stride + width * 4] for y in range(height))
    # A full square is a picture; filled, nothing of it would be left.
    if min(rgba[3::4]) == 255 or not is_one_grey(rgba):
        return None
    return Gdk.MemoryTexture.new(
        width,
        height,
        Gdk.MemoryFormat.R8G8B8A8,
        GLib.Bytes.new(rgba),
        width * 4,
    )


class OneColorIcon(Gtk.Widget):
    """A shape filled with the text colour, which follows the theme."""

    def __init__(self, shape: Gdk.Texture, size: int):
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.shape = shape
        self.set_size_request(size, size)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width, height = self.get_width(), self.get_height()
        ratio = self.shape.get_intrinsic_aspect_ratio()
        drawn = min(width, height * ratio), min(height, width / ratio)
        area = Graphene.Rect().init(
            (width - drawn[0]) / 2, (height - drawn[1]) / 2, *drawn
        )
        snapshot.push_mask(Gsk.MaskMode.ALPHA)
        snapshot.append_texture(self.shape, area)
        snapshot.pop()
        snapshot.append_color(self.get_color(), area)
        snapshot.pop()
