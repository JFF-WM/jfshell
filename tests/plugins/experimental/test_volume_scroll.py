"""The volume capsule: what it fills, and how the wheel's steps are applied."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from src.shared.level_capsule import split_level

SOURCE = (
    Path(__file__).parents[3]
    / "src/plugins/experimental/volume-scroll/volume_scroll.py"
)


@pytest.mark.parametrize(
    "percent, limit, expected",
    [
        (0, 150, (0, 0)),
        (45, 150, (0.45, 0)),
        (100, 150, (1, 0)),
        (125, 150, (1, 0.5)),
        (180, 150, (1, 1)),
        (110, 100, (1, 0)),
    ],
)
def test_split_level(percent, limit, expected):
    assert split_level(percent, limit) == expected


class Pulse:
    def __init__(self, volume):
        self.sink = NS(
            volume=NS(values=[volume]),
            mute=0,
            port_active=NS(description="Headphones"),
            description="Card",
        )
        self.sets = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def server_info(self):
        return NS(default_sink_name="x")

    def get_sink_by_name(self, _name):
        return self.sink

    def volume_set_all_chans(self, sink, volume):
        self.sets.append(round(volume, 3))
        sink.volume.values = [volume]

    def mute(self, sink, mute):
        sink.mute = int(mute)


@pytest.fixture
def plugin(monkeypatch):
    pulse = Pulse(0.45)
    monkeypatch.setitem(
        sys.modules, "pulsectl", NS(Pulse=lambda _name: pulse)
    )

    class Base:
        def __init__(self, _panel):
            self.logger = MagicMock()
            self.jobs, self.states = [], []

        def run_in_thread(self, job):
            self.jobs.append(job)

        def schedule_in_gtk_thread(self, _func, state):
            self.states.append(state)

    monkeypatch.setitem(sys.modules, "src.plugins.core._base", NS(BasePlugin=Base))
    spec = importlib.util.spec_from_file_location("volume_scroll_tested", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    made = module.get_plugin_class()(None)
    made.max_volume_limit = 150
    made.pulse = pulse
    return made


def test_fast_steps_are_not_lost(plugin):
    for _ in range(4):
        plugin._request(steps=5)
    assert len(plugin.jobs) == 1
    plugin.jobs[0]()
    assert plugin.pulse.sets == [0.65]
    plugin._request(steps=-5)
    assert len(plugin.jobs) == 2


def test_stays_within_the_limit(plugin):
    plugin._request(steps=500)
    plugin.jobs.pop()()
    plugin.adjust_volume("-10%")
    plugin.jobs.pop()()
    assert plugin.pulse.sets == [1.5, 0]


def test_mute_keeps_the_volume(plugin):
    plugin.toggle_mute()
    plugin.jobs.pop()()
    state = plugin.states[-1]
    assert state.muted and round(state.percent) == 45 and state.output == "Headphones"
    assert plugin.pulse.sets == []


def test_an_error_does_not_block_the_next_change(plugin):
    plugin.pulse.server_info = MagicMock(side_effect=OSError)
    plugin._request(steps=5)
    plugin.jobs.pop()()
    del plugin.pulse.server_info
    plugin._request(steps=5)
    plugin.jobs.pop()()
    assert plugin.states
