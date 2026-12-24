import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib  # noqa: E402

from src.plugins.experimental.dbus.status_notifier._one_color import (  # noqa: E402
    is_one_grey,
    shape_of,
)

CLEAR = (0, 0, 0, 0)
WHITE = (255, 255, 255, 255)
BLACK = (0, 0, 0, 255)


def pixels(*colors):
    return bytes(part for color in colors for part in color)


@pytest.mark.parametrize(
    "colors, expected",
    [
        ((WHITE, CLEAR, WHITE), True),
        ((BLACK, CLEAR, BLACK), True),
        (((222, 222, 222, 255), WHITE, CLEAR), True),
        ((WHITE, (250, 255, 240, 60), CLEAR), True),  # a soft edge
        ((WHITE, (30, 120, 230, 255), CLEAR), False),  # a coloured dot
        ((WHITE, BLACK, CLEAR), False),  # a drawing in two tones
        ((CLEAR, CLEAR), False),
    ],
)
def test_one_grey(colors, expected):
    assert is_one_grey(pixels(*colors)) is expected


def picture(*colors):
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(pixels(*colors)),
        GdkPixbuf.Colorspace.RGB,
        True,
        8,
        len(colors),
        1,
        len(colors) * 4,
    )


def test_a_white_logo_is_a_shape():
    assert shape_of(picture(WHITE, CLEAR, WHITE)).get_width() == 3


def test_a_full_square_stays_a_picture():
    assert shape_of(picture(WHITE, WHITE)) is None
