"""Tests: names and texts of the panel icons card (_panel_icons.py)."""

from src.plugins.experimental.home._panel_icons import (
    KNOWN,
    count_text,
    describe,
    tooltip,
)
from src.shared.icon_theme import DIRECTORY

ID = "org.jfshell.plugin."


def test_describe():
    assert describe(ID + "power_icon", "Battery Icon") == (
        "Battery",
        "tabler-battery-3-symbolic",
    )
    assert describe(ID + "screen_recorder", "Screen Recorder") == (
        "Screen Recorder",
        "tabler-video-symbolic",
    )
    assert describe("me.mine", "Mine Icon") == ("Mine", "tabler-puzzle-symbolic")
    assert describe("me.my_plugin", "")[0] == "My plugin"


def test_every_icon_exists():
    for short in KNOWN:
        icon = describe(ID + short, "")[1]
        assert list(DIRECTORY.rglob(f"{icon}.svg")), icon


def test_texts():
    assert count_text([True, False, True]) == "2 of 3 shown"
    assert "click to hide" in tooltip("Sound", True, False)
    assert "click to show" in tooltip("Sound", False, True)
    assert "appears when" in tooltip("Updates", True, True)
