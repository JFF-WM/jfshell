"""Tests for the jff ``show-desktop`` toggle through the IPC."""

import pytest

from src.core.compositor import ipc as ipc_module
from src.core.compositor.ipc import IPC


def _ipc():
    return IPC.__new__(IPC)


@pytest.mark.parametrize("active", [True, False])
def test_toggle_show_desktop_returns_the_state(monkeypatch, active):
    sent = []

    def fake(cmd, timeout=2.0):
        sent.append(cmd)
        return {"ok": True, "active": active, "windows": 3}

    monkeypatch.setattr(ipc_module, "jff_msg", fake)
    assert _ipc().toggle_show_desktop() is active
    assert sent == ["show-desktop"]


def test_toggle_show_desktop_refused_is_none(monkeypatch):
    monkeypatch.setattr(
        ipc_module, "jff_msg", lambda cmd, timeout=2.0: {"ok": False, "error": "no"}
    )
    assert _ipc().toggle_show_desktop() is None


def test_toggle_show_desktop_is_none_when_jff_is_unreachable(monkeypatch):
    def boom(cmd, timeout=2.0):
        raise ConnectionRefusedError("no running jff found")

    monkeypatch.setattr(ipc_module, "jff_msg", boom)
    assert _ipc().toggle_show_desktop() is None
