"""Tests for the brightness command of the jff IPC (src/core/compositor/ipc.py)."""

import json

import pytest

from src.core.compositor import ipc as ipc_module
from src.core.compositor.ipc import IPC


def test_brightness_command_lines():
    assert IPC.brightness_command() == "brightness get"
    assert IPC.brightness_command("up") == "brightness up"
    assert IPC.brightness_command("down", 10) == "brightness down 10"
    assert IPC.brightness_command("set", 1) == "brightness set 1"
    assert IPC.brightness_command("set", 100) == "brightness set 100"


def test_brightness_command_puts_the_monitor_last():
    assert (
        IPC.brightness_command("get", None, "card1-DP-1") == "brightness get card1-DP-1"
    )
    assert (
        IPC.brightness_command("up", None, "card1-DP-1") == "brightness up card1-DP-1"
    )
    assert (
        IPC.brightness_command("down", 10, "card1-DP-1")
        == "brightness down 10 card1-DP-1"
    )
    assert (
        IPC.brightness_command("set", 40, "card1-HDMI-A-2")
        == "brightness set 40 card1-HDMI-A-2"
    )


@pytest.mark.parametrize("monitor", ["", "42", "DP 1"])
def test_brightness_command_refuses_names_jff_would_misread(monitor):
    with pytest.raises(ValueError):
        IPC.brightness_command("get", None, monitor)


def test_output_names():
    reply = {
        "ok": True,
        "outputs": [
            {"name": "card1-DP-1"},
            {"name": "card1-HDMI-A-2"},
            {"x": 1},
            "junk",
        ],
    }
    assert IPC.output_names(reply) == ["card1-DP-1", "card1-HDMI-A-2"]
    assert IPC.output_names({"ok": False, "error": "x"}) == []
    assert IPC.output_names({"ok": True}) == []
    assert IPC.output_names(None) == []


@pytest.mark.parametrize(
    "action, value",
    [
        ("set", None),
        ("set", 0),
        ("set", 101),
        ("up", 0),
        ("set", "x"),
        ("set", 5.0),
        ("set", True),
        ("get", 5),
        ("dim", None),
    ],
)
def test_brightness_command_refuses_what_jff_refuses(action, value):
    with pytest.raises(ValueError):
        IPC.brightness_command(action, value)


def _ipc():
    return IPC.__new__(IPC)  # no connection needed for these calls


def test_brightness_passes_the_reply_through(monkeypatch):
    sent = []
    reply = {"ok": True, "backend": "ddc", "output": "card1-DP-1", "pending": True}
    monkeypatch.setattr(
        ipc_module, "jff_msg", lambda cmd, *a, **k: sent.append(cmd) or reply
    )
    assert _ipc().brightness("set", 30) == reply
    assert _ipc().brightness("set", 30, "card1-DP-1") == reply
    assert sent == ["brightness set 30", "brightness set 30 card1-DP-1"]


def test_brightness_monitors_reads_outputs(monkeypatch):
    sent = []
    reply = {"ok": True, "outputs": [{"name": "card1-DP-1"}]}
    monkeypatch.setattr(
        ipc_module, "jff_msg", lambda cmd, *a, **k: sent.append(cmd) or reply
    )
    assert _ipc().brightness_monitors() == ["card1-DP-1"]
    assert sent == ["outputs"]

    def unreachable(cmd, *a, **k):
        raise ConnectionRefusedError("no running jff found")

    monkeypatch.setattr(ipc_module, "jff_msg", unreachable)
    assert _ipc().brightness_monitors() == []


def test_brightness_turns_failures_into_error_replies(monkeypatch):
    def unreachable(cmd, *a, **k):
        raise ConnectionRefusedError("no running jff found")

    monkeypatch.setattr(ipc_module, "jff_msg", unreachable)
    reply = _ipc().brightness()
    assert reply["ok"] is False and "no running jff found" in reply["error"]

    def garbage(cmd, *a, **k):
        raise json.JSONDecodeError("bad", "x", 0)

    monkeypatch.setattr(ipc_module, "jff_msg", garbage)
    assert _ipc().brightness()["ok"] is False

    assert _ipc().brightness("set", 0) == {
        "ok": False,
        "error": "brightness value must be 1..100",
    }
