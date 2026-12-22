"""Tests: what the popover says and where it draws the monitors (_stage.py)."""

import os

import pytest

from src.shared.monitor_layout import monitor_rects
from src.plugins.extra.screen_recorder._stage import (
    COUNTDOWNS,
    FRAME_RATES,
    level_of,
    next_choice,
    next_quality,
    quality_label,
    read_audio,
    recent_files,
    record_label,
    recording_title,
    size_text,
    time_text,
)


def monitor(name, x, y, width, height):
    return {"name": name, "geometry": dict(x=x, y=y, width=width, height=height)}


def test_monitors_are_drawn_as_they_are_on_the_desk():
    desk = [monitor("L", -1920, 0, 1920, 1080), monitor("R", 0, 0, 1920, 1080)]
    rects = monitor_rects(desk, 384, 200, gap=0)
    assert rects == {"L": (0, 46, 192, 108), "R": (192, 46, 192, 108)}


def test_monitors_stay_inside_and_apart():
    desk = [monitor("A", 0, 0, 2560, 1440), monitor("B", 2560, 360, 1080, 1920)]
    rects = monitor_rects(desk, 324, 124)
    for x, y, width, height in rects.values():
        assert x >= 0 and y >= 0 and x + width <= 324 and y + height <= 124
    a, b = rects["A"], rects["B"]
    assert a[0] + a[2] < b[0]


def test_monitors_without_a_size_are_left_out():
    assert monitor_rects([], 100, 100) == {}
    assert monitor_rects([{"name": "X"}, monitor("Y", 0, 0, 0, 0)], 9, 9) == {}


def test_choices_go_round():
    assert [next_choice(FRAME_RATES, v) for v in (30, 60, 120)] == [60, 120, 30]
    assert next_choice(FRAME_RATES, 45) == 60
    assert next_choice(FRAME_RATES, 240) == 30
    assert next_choice(COUNTDOWNS, 10) == 0
    assert [next_quality(v) for v in (30, 23, 18, 21)] == [23, 18, 30, 23]
    assert quality_label(18) == "High quality"
    assert quality_label(21) == "Quality 21"


def test_the_red_button_says_what_it_records():
    assert record_label("screen", "DP-1", 2, None) == "Record DP-1"
    assert record_label("screen", None, 1, None) == "Record the screen"
    assert record_label("screen", None, 2, None) == "Record both monitors"
    assert record_label("screen", None, 3, None) == "Record all monitors"
    assert record_label("window", "DP-1", 2, "Firefox") == "Record Firefox"
    assert record_label("window", None, 2, None) == "No open windows"
    assert record_label("region", None, 2, None) == "Choose an area and record"


def test_recording_title():
    assert recording_title("DP-1", None, False) == "Recording DP-1"
    assert recording_title(None, "Firefox", False) == "Recording Firefox"
    assert recording_title(None, None, False) == "Recording the screen"
    assert recording_title("DP-1", None, True) == "Recording an area"


def test_texts():
    assert [time_text(s) for s in (0, 161.9, 3762)] == ["00:00", "02:41", "1:02:42"]
    sizes = [size_text(s) for s in (0, 184e6, 2.13e9, 212.4e9)]
    assert sizes == ["0 MB", "184 MB", "2.1 GB", "212 GB"]


def test_level_of():
    assert level_of(0) == 0
    assert level_of(1) == 1
    assert level_of(0.1) == pytest.approx(0.6)
    assert level_of(0.0001) == 0


def test_read_audio():
    assert read_audio("desktop mic") == ["desktop", "mic"]
    assert read_audio(None) == read_audio("") == []


def test_recent_files(tmp_path):
    for age, name in enumerate(("a", "b", "c", "d")):
        path = tmp_path / f"jfshell-recording-{name}.mp4"
        path.write_bytes(b"x")
        os.utime(path, (1000 - age, 1000 - age))
    (tmp_path / "jfshell-recording-empty.mp4").write_bytes(b"")
    (tmp_path / "holiday.mp4").write_bytes(b"x")
    names = [os.path.basename(p)[18:-4] for p in recent_files(str(tmp_path), 3)]
    assert names == ["a", "b", "c"]
    assert recent_files(str(tmp_path / "gone"), 3) == []
