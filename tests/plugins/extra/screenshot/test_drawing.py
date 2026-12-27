import pytest

cairo = pytest.importorskip("cairo")

from src.plugins.extra.screenshot import _drawing as drawing
from src.plugins.extra.screenshot._drawing import Document, Shape
from src.plugins.extra.screenshot._model import Rect

RED = (1.0, 0.0, 0.0)


def picture(width=100, height=80):
    """White on the left, black on the right."""
    surface = drawing.blank(width, height)
    context = cairo.Context(surface)
    context.set_source_rgb(1, 1, 1)
    context.paint()
    context.set_source_rgb(0, 0, 0)
    context.rectangle(width // 2, 0, width, height)
    context.fill()
    return surface


def pixel(surface, x, y):
    """Red, green, blue."""
    surface.flush()
    at = y * surface.get_stride() + x * 4
    blue, green, red = bytes(surface.get_data()[at : at + 3])
    return red, green, blue


def shape(kind, *points, text="", width=4):
    return Shape(kind, points, RED, width, text)


@pytest.mark.parametrize(
    "made, at",
    [
        (shape(drawing.ARROW, (10, 40), (45, 40)), (38, 40)),
        (shape(drawing.BOX, (10, 10), (40, 60)), (10, 35)),
        (shape(drawing.OVAL, (10, 10), (40, 60)), (10, 35)),
        (shape(drawing.PEN, (5, 5), (20, 20), (40, 40)), (20, 20)),
        (shape(drawing.NUMBER, (25, 40), text="1", width=3), (12, 40)),
    ],
)
def test_shapes_are_drawn(made, at):
    document = Document(picture())
    document.add(made)
    red, green, _ = pixel(document.result(), *at)
    assert red > 200 and green < 80


def test_the_marker_lets_through_what_is_under_it():
    document = Document(picture())
    document.add(shape(drawing.MARKER, (5, 40), (95, 40)))
    result = document.result()
    assert pixel(result, 20, 40)[1] < 160
    assert pixel(result, 80, 40) == (0, 0, 0)


def test_hidden_letters_are_gone():
    surface = picture()
    context = cairo.Context(surface)
    context.set_source_rgb(0, 0, 0)
    context.rectangle(20, 20, 1, 30)
    context.fill()
    document = Document(surface)
    document.add(shape(drawing.HIDE, (14, 14), (42, 56)))
    result = document.result()
    assert pixel(result, 20, 30) == pixel(result, 15, 30)
    assert pixel(result, 20, 30) != pixel(result, 38, 30)


def test_hiding_beyond_the_picture():
    document = Document(picture())
    document.add(shape(drawing.HIDE, (-50, -50), (30, 30)))
    document.add(shape(drawing.HIDE, (200, 200), (300, 300)))
    document.result()


def test_numbers_are_not_joined():
    document = Document(picture(300, 80))
    for x in (30, 130):
        document.add(shape(drawing.NUMBER, (x, 40), text="1", width=3))
    assert pixel(document.result(), 80, 40) == (255, 255, 255)
    assert document.next_number == 3


def test_undo_goes_over_drawings_and_cuts():
    document = Document(picture())
    document.add(shape(drawing.BOX, (10, 10), (40, 60)))
    document.cut(Rect(20, 10, 50, 40))
    result = document.result()
    assert (result.get_width(), result.get_height()) == (50, 40)
    document.undo()
    assert document.crop == Rect(0, 0, 100, 80)
    document.undo()
    assert not document.shapes and not document.can_undo
    document.redo()
    document.add(shape(drawing.PEN, (0, 0), (9, 9)))
    assert not document.can_redo


def test_what_is_kept():
    document = Document(picture())
    assert not document.changed
    document.add(shape(drawing.PEN, (0, 0), (9, 9)))
    document.keep()
    document.undo()
    assert document.changed
    document.redo()
    assert not document.changed
    document.undo()
    # Another way from here: what was kept can't come back.
    document.add(shape(drawing.PEN, (5, 5), (9, 9)))
    assert document.changed


def test_a_click_draws_nothing():
    assert not shape(drawing.ARROW, (5, 5), (6, 5)).is_seen
    assert not shape(drawing.TEXT, (5, 5), text="  ").is_seen
    assert shape(drawing.NUMBER, (5, 5), text="1").is_seen


def test_a_picture_is_opened_as_it_was(tmp_path):
    path = str(tmp_path / "a.png")
    picture().write_to_png(path)
    opened = drawing.open_picture(path)
    assert pixel(opened, 10, 10) == (255, 255, 255)
    assert pixel(opened, 90, 10) == (0, 0, 0)
    (tmp_path / "b.png").write_text("no picture")
    assert drawing.open_picture(str(tmp_path / "b.png")) is None
