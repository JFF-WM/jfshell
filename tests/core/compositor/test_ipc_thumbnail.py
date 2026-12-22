"""Tests: asking jff for a picture of a window (src/core/compositor/ipc.py)."""

import pytest

from src.core.compositor import ipc as ipc_module
from src.core.compositor.ipc import IPC

OLD_JFF = {"ok": False, "error": '"raw" is not `own`'}
OLDER_JFF = {
    "ok": False,
    "error": "window-thumbnail needs ID and optionally MAXW MAXH",
}


@pytest.fixture
def jff(monkeypatch):
    """What jff answers to a raw request, and the commands it got."""

    class Jff:
        raw = {"ok": True, "path": "/t.rgba", "width": 4, "height": 2, "format": "rgba"}
        sent = []

    Jff.sent = []

    def msg(command, *_args):
        Jff.sent.append(command)
        if command.endswith(" raw"):
            return Jff.raw
        return {"ok": True, "path": "/t.png", "width": 4, "height": 2}

    monkeypatch.setattr(ipc_module, "jff_msg", msg)
    return Jff


def client():
    return IPC.__new__(IPC)


def test_bare_pixels_are_only_asked_for_when_wanted(jff):
    ipc = client()
    assert ipc.get_window_thumbnail(3, 32, 20)["format"] == "png"
    assert ipc.get_window_thumbnail(3, 32, 20, raw=True)["format"] == "rgba"
    assert jff.sent == ["window-thumbnail 3 32 20", "window-thumbnail 3 32 20 raw"]


@pytest.mark.parametrize("answer", [OLD_JFF, OLDER_JFF])
def test_an_older_jff_gives_a_png_and_is_not_asked_again(jff, answer):
    jff.raw = answer
    ipc = client()
    for _ in range(2):
        assert ipc.get_window_thumbnail(3, 32, 20, raw=True)["path"] == "/t.png"
    assert [c.endswith("raw") for c in jff.sent] == [True, False, False]


def test_a_window_that_is_gone_says_nothing_about_jff(jff):
    jff.raw = {"ok": False, "error": "no window with id 3"}
    ipc = client()
    assert ipc.get_window_thumbnail(3, 32, 20, raw=True) is None
    assert ipc._raw_thumbnails
