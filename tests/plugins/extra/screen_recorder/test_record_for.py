"""A recording that another plugin asked for."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.plugins.extra.screen_recorder import screen_recorder as module


@pytest.fixture
def recorder():
    cls = module.get_plugin_class()

    class Recorder(cls):
        def __init__(self):
            self.needs_build = self.recording = self.selecting = False
            self.discarding = False
            self.waiting = self.receiver = None
            self.btn, self.view, self.meter = MagicMock(), MagicMock(), MagicMock()
            self.popover = MagicMock()
            # A popover tells when it closes.
            self.popover.popdown = lambda: self.on_popover_visible(
                SimpleNamespace(get_visible=lambda: False), None
            )
            self.saved_files = []

        plugin_loader = MagicMock()
        logger = MagicMock()
        run_in_thread = MagicMock()
        notify_send = MagicMock()

        def notify_saved(self, files):
            self.saved_files += files

        def delete(self, files):
            pass

    return Recorder()


def test_the_files_go_to_who_asked(recorder):
    got = []
    assert recorder.record_for(got.append) == ""
    recorder.recording = True
    recorder.finished(["a.mp4"], None)
    assert got == [["a.mp4"]] and recorder.saved_files == []
    recorder.recording = True
    recorder.finished(["b.mp4"], None)
    assert got == [["a.mp4"]] and recorder.saved_files == ["b.mp4"]


def test_told_when_there_is_no_recording(recorder):
    got = []
    recorder.record_for(got.append)
    recorder.popover.popdown()
    recorder.record_for(got.append)
    recorder.recording = recorder.discarding = True
    recorder.finished(["a.mp4"], None)
    recorder.discarding = False
    recorder.record_for(got.append)
    recorder.recording = True
    recorder.finished([], "no encoder")
    assert got == [None, None, None]


def test_one_at_a_time(recorder):
    recorder.recording = True
    assert recorder.record_for(print)
    recorder.recording, recorder.needs_build = False, True
    assert recorder.record_for(print)
    assert recorder.receiver is None
