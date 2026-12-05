import struct
import subprocess

import pytest

from src.plugins.extra.screen_recorder._recording import (
    CROP_FORMAT,
    MSG_SETUP,
    MSG_SETUP_REGION,
    SETUP_FORMAT,
    RecorderError,
    pack_setup,
)
from src.plugins.extra.screen_recorder._region import (
    SLURP_FORMAT,
    Region,
    parse_slurp,
    region_pixels,
    select_region,
)


def finished(code, out="", err=""):
    return lambda cmd, **_: subprocess.CompletedProcess(cmd, code, out, err)


def test_slurp_output_is_read():
    assert parse_slurp("DP-1\t10 20 300 200\n") == Region("DP-1", 10, 20, 300, 200)


@pytest.mark.parametrize(
    "text", ["", "DP-1\t1 2 3", "<unknown>\t1 2 300 200", "DP-1\t1 2 0 5"]
)
def test_bad_slurp_output_is_refused(text):
    with pytest.raises(RecorderError):
        parse_slurp(text)


def test_cancelling_slurp_gives_no_region():
    assert select_region("slurp", finished(1, err="selection cancelled\n")) is None


def test_a_failing_slurp_is_reported():
    with pytest.raises(RecorderError, match="no layer shell"):
        select_region("slurp", finished(1, err="no layer shell"))


def test_a_selection_is_returned():
    region = select_region("slurp", finished(0, "HDMI-A-2\t0 0 640 480\n"))
    assert region == Region("HDMI-A-2", 0, 0, 640, 480)


def test_logical_pixels_become_buffer_pixels():
    region = Region("DP-1", 100, 50, 400, 300, 1280, 720)
    assert region_pixels(region, (1920, 1080)) == (150, 75, 600, 450)


def test_sides_are_even_and_stay_inside_the_picture():
    region = Region("DP-1", 1700, 900, 500, 301, 1920, 1080)
    assert region_pixels(region, (1920, 1080)) == (1700, 900, 220, 180)


def test_a_tiny_region_is_refused():
    with pytest.raises(RecorderError, match="at least"):
        region_pixels(Region("DP-1", 0, 0, 50, 50, 1920, 1080), (1920, 1080))


def setup(**over):
    return pack_setup(
        (1920, 1080),
        1,
        3,
        0,
        [(0, 7680)],
        30,
        23,
        "h264_vaapi",
        "/dev/dri/renderD128",
        "/tmp/a.mp4",
        **over,
    )


def test_a_setup_without_a_region_is_unchanged():
    message = setup()
    assert len(message) == struct.calcsize(SETUP_FORMAT)
    assert struct.unpack_from("<I", message)[0] == MSG_SETUP


def test_a_region_is_appended_under_its_own_message_kind():
    message = setup(crop=(2, 4, 640, 480))
    assert struct.unpack_from("<I", message)[0] == MSG_SETUP_REGION
    tail = message[struct.calcsize(SETUP_FORMAT) :]
    assert struct.unpack(CROP_FORMAT, tail) == (2, 4, 640, 480)


def test_what_slurp_prints_for_our_format_is_read_back():
    # slurp fills in the % sequences and copies everything else as it is.
    printed = SLURP_FORMAT
    for key, value in (
        ("o", "HDMI-A-2"),
        ("X", 1477),
        ("Y", 247),
        ("W", 640),
        ("H", 303),
    ):
        printed = printed.replace(f"%{key}", str(value))
    assert parse_slurp(printed + "\n") == Region("HDMI-A-2", 1477, 247, 640, 303)
