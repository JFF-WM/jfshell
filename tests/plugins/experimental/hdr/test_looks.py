"""Tests: what is sent to jff and kept for each monitor (_client.py, _looks.py)."""

import pytest

from src.plugins.experimental.hdr._client import HdrClient, HdrError
from src.plugins.experimental.hdr._looks import (
    MINE,
    MODES,
    changes,
    from_old_settings,
    look_of,
    mode_of,
    mode_part,
    status_text,
    updated,
)


class Jff:
    """Answers like jff, and refuses what jff refuses."""

    KEYS = {"peak", "tone-map", "contrast", "black-level", "saturation"}
    KEYS |= {"white-balance", "gamut-map"}

    def __init__(self, *names):
        self.monitors = {
            name: {"hdr": False, "sdr_white": 203, "settings": {}} for name in names
        }
        self.lines = []

    def __call__(self, line):
        self.lines.append(line)
        word, *args = line.split()
        if word == "outputs":
            return {"ok": True, "outputs": [self.output(n) for n in self.monitors]}
        monitor = self.monitors.get(args[0] if word.startswith("hdr-") else args[-1])
        if monitor is None:
            return {"ok": False, "error": "no such monitor"}
        if word == "hdr":
            monitor["hdr"] = args[0] == "on"
        elif word == "sdr-white":
            monitor["sdr_white"] = int(args[0])
        elif word == "hdr-get":
            settings = {k.replace("-", "_"): v for k, v in monitor["settings"].items()}
            return {"ok": True, "settings": settings, "changed": [], "kdl": ""}
        elif word == "hdr-set":
            return self.set(monitor["settings"], args[1], args[2:])
        return {"ok": True}

    def set(self, settings, key, values):
        if key not in self.KEYS:
            return {"ok": False, "error": f"{key} is not a setting"}
        if values == ["default"]:
            settings.pop(key, None)
        elif key == "peak":
            if not values[0].isdigit():
                return {"ok": False, "error": f"{values[0]} is not a luminance"}
            settings[key] = int(values[0])
        elif key.endswith("-map"):
            settings[key] = values[0]
        else:
            numbers = [float(v) for v in values]
            settings[key] = numbers if key == "white-balance" else numbers[0]
        return {"ok": True}

    def output(self, name):
        monitor = self.monitors[name]
        on = monitor["hdr"]
        hdr = {"requested": on, "active": on, "sdr_white": monitor["sdr_white"]}
        hdr["peak"] = 1000 if on else None
        return {"name": name, "hdr": hdr}


def test_every_setting_is_one_jff_takes():
    jff = Jff("DP-1")
    client = HdrClient(jff)
    wanted = {
        "sdr_white": 250,
        "contrast": 1.5,
        "black_level": -0.5,
        "saturation": 1.1,
        "tone_map": "bt2390",
        "peak": 600,
        "white_balance": [1.0, 0.95, 0.9],
        "gamut_map": "clip",
    }
    for key, value in wanted.items():
        client.set("DP-1", key, value)
    assert look_of(client.state("DP-1")) == wanted
    client.set("DP-1", "peak", None)
    assert "peak" not in look_of(client.state("DP-1"))
    with pytest.raises(HdrError):
        client.set("DP-1", "unknown", 1.0)


def test_an_unknown_peak_is_never_made_up():
    client = HdrClient(Jff("DP-1"))
    state = client.state("DP-1")
    assert state.peak is None and "peak" not in look_of(state)
    client.set_enabled("DP-1", True)
    state = client.state("DP-1")
    assert (state.peak, state.peak_set) == (1000, None)
    assert "peak" not in updated({}, state)["look"]
    assert status_text(state) == "On · up to 1000 nits"


def test_modes_are_recognised_and_leave_the_monitor_settings_alone():
    client = HdrClient(Jff("DP-1"))
    client.set("DP-1", "peak", 700)
    client.set("DP-1", "white_balance", [1.0, 0.9, 0.9])
    assert mode_of(look_of(client.state("DP-1"))) == "desktop"
    for mode in MODES:
        for key, value in changes(look_of(client.state("DP-1")), mode.look):
            client.set("DP-1", key, value)
        look = look_of(client.state("DP-1"))
        assert mode_of(look) == mode.key
        assert (look["peak"], look["white_balance"]) == (700, [1.0, 0.9, 0.9])
    client.set("DP-1", "contrast", 1.5)
    assert mode_of(look_of(client.state("DP-1"))) == MINE


def test_changes_only_has_what_differs():
    now = {"sdr_white": 203, "contrast": 1.0, "white_balance": [1.0, 1.0, 1.0]}
    assert changes(now, dict(now)) == []
    assert changes(now, {"contrast": 1.2, "sdr_white": 203}) == [("contrast", 1.2)]
    assert changes(now, {"white_balance": [1.0, 0.9, 1.0]}) == [
        ("white_balance", [1.0, 0.9, 1.0])
    ]


def test_the_own_mode_survives_a_ready_made_one():
    client = HdrClient(Jff("DP-1"))
    client.set("DP-1", "contrast", 1.4)
    own = updated({}, client.state("DP-1"))
    assert own[MINE] == mode_part(own["look"]) and own[MINE]["contrast"] == 1.4
    client.set("DP-1", "contrast", 1.0)
    after = updated(own, client.state("DP-1"))
    assert mode_of(after["look"]) == "desktop"
    assert after[MINE]["contrast"] == 1.4
    assert MINE not in updated({}, client.state("DP-1"))


def test_old_settings_become_the_own_mode():
    old = {
        "enabled": False,
        "sdr_white": 203.0,
        "peak": 100.0,
        "contrast": 1.5,
        "black_level": 0.0,
        "saturation": 1.0,
        "white_balance": [1.0, 1.0, 1.0],
        "tone_map": "knee",
        "gamut_map": "compress",
    }
    mine = from_old_settings(old)
    assert mine["contrast"] == 1.5 and "peak" not in mine
    assert from_old_settings({**old, "contrast": 1.0}) == {}  # nothing of its own
    assert from_old_settings({}) == from_old_settings(None) == {}
