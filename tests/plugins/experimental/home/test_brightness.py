"""Tests for the brightness helpers of the home plugin (_brightness.py)."""

import importlib.util
import sys
from pathlib import Path

_MODULE = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "plugins"
    / "experimental"
    / "home"
    / "_brightness.py"
)
_spec = importlib.util.spec_from_file_location("home_brightness", _MODULE)
br = importlib.util.module_from_spec(_spec)
sys.modules["home_brightness"] = br
_spec.loader.exec_module(br)


def test_backlight_reply_has_the_real_level():
    reply = {
        "ok": True,
        "device": "intel_backlight",
        "percent": 50,
        "level": 480,
        "max": 960,
    }
    assert br.parse_reply(reply) == br.BrightnessReply(br.BACKLIGHT, percent=50)


def test_ddc_reply_is_pending_without_a_level():
    reply = {"ok": True, "backend": "ddc", "output": "card1-DP-1", "pending": True}
    assert br.parse_reply(reply) == br.BrightnessReply(br.DDC)


def test_error_reply_keeps_jff_sentence():
    reply = {"ok": False, "error": "ddcutil is not installed"}
    assert br.parse_reply(reply) == br.BrightnessReply(
        br.ERROR, error="ddcutil is not installed"
    )


def test_odd_replies_are_errors():
    assert br.parse_reply(None).kind == br.ERROR
    assert br.parse_reply({"ok": False}).error == "brightness failed"
    assert br.parse_reply({"ok": True}).kind == br.ERROR
    assert br.parse_reply({"ok": True, "percent": True}).kind == br.ERROR


def test_backlight_percent_is_clamped():
    assert br.parse_reply({"ok": True, "percent": 0}).percent == 1
    assert br.parse_reply({"ok": True, "percent": 150}).percent == 100
    assert br.parse_reply({"ok": True, "percent": 49.6}).percent == 50


def test_clamp_percent():
    assert br.clamp_percent(0) == 1
    assert br.clamp_percent(101) == 100
    assert br.clamp_percent(42.4) == 42
    assert br.clamp_percent("x") == 100


def test_percent_label():
    assert br.percent_label(None, None) == ""
    assert br.percent_label(40, br.BACKLIGHT) == "40%"
    assert br.percent_label(40, br.DDC) == "≈40%"


def test_short_monitor_name():
    assert br.short_monitor_name("card1-DP-1") == "DP-1"
    assert br.short_monitor_name("card12-HDMI-A-2") == "HDMI-A-2"
    assert br.short_monitor_name("eDP-1") == "eDP-1"


def test_slider_monitors():
    names = ["card1-DP-1", "card1-HDMI-A-2"]
    assert br.slider_monitors(br.DDC, names) == names
    assert br.slider_monitors(None, names) == names
    # A backlight ignores MONITOR: one slider for the panel.
    assert br.slider_monitors(br.BACKLIGHT, names) == [None]
    assert br.slider_monitors(br.DDC, []) == [None]


def test_average_level():
    assert br.average_level([]) is None
    assert br.average_level([None, None]) is None
    assert br.average_level([40, None, 60]) == 50
