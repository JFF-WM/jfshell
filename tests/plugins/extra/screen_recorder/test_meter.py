"""Tests: listening to the chosen sources (_meter.py)."""

import io
import struct
import threading

from src.plugins.extra.screen_recorder._meter import (
    CHUNK_BYTES,
    Listener,
    Meter,
    listen_command,
    peak_of,
)


def test_peak_of():
    assert peak_of(struct.pack("<3h", 0, 100, -16384)) == 0.5
    assert peak_of(b"") == peak_of(b"x") == 0


def test_listen_command():
    assert listen_command("spk.monitor")[-1] == "--device=spk.monitor"
    assert not any("--device" in part for part in listen_command("default"))
    streams = {7: 42}
    assert listen_command("app:7:Firefox", streams.get)[-1] == "--monitor-stream=42"
    assert listen_command("app:8:Gone", streams.get) is None


class Process:
    def __init__(self):
        self.stdout = io.BytesIO(struct.pack("<h", 32767) * (CHUNK_BYTES // 2))
        self.ended = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def terminate(self):
        self.ended = True


def test_a_listener_reports_levels_and_ends_its_process():
    process, levels, got = Process(), [], threading.Event()

    def on_level(level):
        levels.append(level)
        got.set()

    listener = Listener(
        "x", on_level, spawn=lambda *a, **k: process, command=lambda token: ["x"]
    )
    assert got.wait(3)
    listener.stop()
    assert levels[0] > 0.99
    assert process.ended


class FakeListener:
    made = []

    def __init__(self, token, _on_level):
        self.token, self.stopped = token, False
        FakeListener.made.append(self)

    def stop(self):
        self.stopped = True


def test_only_what_is_chosen_is_opened_and_only_while_started():
    FakeListener.made = made = []
    meter = Meter(lambda *_: None, FakeListener)
    meter.listen({"computer": "spk.monitor"})
    assert made == []
    meter.start()
    meter.listen({"computer": "spk.monitor", "microphone": "default"})
    assert [listener.token for listener in made] == ["spk.monitor", "default"]
    meter.listen({"computer": "bt.monitor"})
    assert [listener.stopped for listener in made] == [True, True, False]
    meter.stop()
    assert made[2].stopped
