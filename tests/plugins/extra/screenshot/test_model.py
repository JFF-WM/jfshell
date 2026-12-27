import os
from datetime import datetime

import pytest

from src.plugins.extra.screenshot import _model as model
from src.plugins.extra.screenshot._model import Rect

SCREEN = Rect(0, 0, 1000, 600)


def test_corners_in_any_order():
    assert model.from_corners((30, 40), (10, 5)) == Rect(10, 5, 20, 35)


@pytest.mark.parametrize(
    "point, grip",
    [
        ((100, 100), "nw"),
        ((300, 200), "se"),
        ((200, 97), "n"),
        ((303, 150), "e"),
        ((200, 150), "move"),
        ((50, 50), ""),
    ],
)
def test_what_a_press_takes(point, grip):
    assert model.grip_at(Rect(100, 100, 200, 100), point) == grip


def test_a_small_selection_can_be_made_bigger():
    assert model.grip_at(Rect(10, 10, 6, 6), (17, 17)) == "se"


def test_pulling_a_grip():
    rect = Rect(100, 100, 200, 100)
    assert model.dragged(rect, "se", (50, 20), SCREEN) == Rect(100, 100, 250, 120)
    assert model.dragged(rect, "w", (250, 90), SCREEN) == Rect(300, 100, 50, 100)
    assert model.dragged(rect, "n", (0, -900), SCREEN) == Rect(100, 0, 200, 200)
    assert model.dragged(rect, "move", (5000, -5000), SCREEN) == Rect(800, 0, 200, 100)


def test_pixels_of_a_scaled_monitor_touch_each_other():
    left, right = Rect(0, 0, 33.4, 10), Rect(33.4, 0, 20, 10)
    assert left.pixels(1.5, 1.5).right == right.pixels(1.5, 1.5).x


def test_windows_of_a_monitor_left_of_the_others():
    def window(x, y, width, height):
        return {"geometry": {"x": x, "y": y, "width": width, "height": height}}

    windows = [window(-1645, 15, 1630, 1000), window(-4205, 15, 2270, 1050), {}]
    found = model.window_rects(windows, Rect(-1920, 0, 1920, 1080))
    assert found == [Rect(275, 15, 1630, 1000)]
    partly = model.window_rects(
        [window(-2000, -10, 200, 100)], Rect(-1920, 0, 1920, 1080)
    )
    assert partly == [Rect(0, 0, 120, 90)]


def test_the_buttons_stay_on_the_monitor():
    size = (300, 50)
    assert model.place_bar(Rect(400, 100, 200, 100), size, SCREEN) == (350, 212)
    assert model.place_bar(Rect(0, 400, 50, 180), size, SCREEN) == (12, 338)
    assert model.place_bar(SCREEN, size, SCREEN) == (350, 538)


def test_next_choice():
    assert model.next_choice(model.DELAYS, 10) == 0
    assert model.next_choice(model.DELAYS, 7) == 0
    assert model.next_choice(model.AFTER, "edit") == "copy"


def test_names_are_not_used_twice(tmp_path):
    now = datetime(2026, 12, 27, 14, 30, 5)
    first = model.new_path(str(tmp_path), now)
    assert os.path.basename(first) == "Screenshot from 2026-12-27 14-30-05.png"
    open(first, "w").close()
    assert model.new_path(str(tmp_path), now).endswith("14-30-05 (1).png")


def test_recent_files(tmp_path):
    for age, name in enumerate(("new.png", "old.JPG", "older.png", "text.txt")):
        (tmp_path / name).write_bytes(b"x")
        os.utime(tmp_path / name, (1000 - age, 1000 - age))
    (tmp_path / "empty.png").touch()
    names = [os.path.basename(p) for p in model.recent_files(str(tmp_path), 2)]
    assert names == ["new.png", "old.JPG"]
    assert model.recent_files(str(tmp_path / "gone"), 3) == []
