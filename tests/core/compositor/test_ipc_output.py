"""Tests for creating a transient output through the jff IPC."""

import pytest

from src.core.compositor import ipc as ipc_module
from src.core.compositor.ipc import IPC


def _ipc():
    return IPC.__new__(IPC)


def test_output_create_command_line():
    assert IPC.output_create_command() == "output create 1920x1080"
    assert IPC.output_create_command(1280, 720) == "output create 1280x720"


@pytest.mark.parametrize("size", [(0, 1080), (1920, -1), (1.5, 10), ("1920", 1080), (True, 5)])
def test_output_create_command_refuses_bad_sizes(size):
    with pytest.raises(ValueError):
        IPC.output_create_command(*size)


def test_create_output_returns_the_new_name(monkeypatch):
    sent = []

    def fake(cmd, timeout=2.0):
        sent.append(cmd)
        return {"ok": True, "output": "TRANSIENT-0", "width": 1920, "height": 1080}

    monkeypatch.setattr(ipc_module, "jff_msg", fake)
    assert _ipc().create_output(1920, 1080) == "TRANSIENT-0"
    assert sent == ["output create 1920x1080"]


@pytest.mark.parametrize(
    "reply",
    [{"ok": False, "error": "no"}, {"ok": True}, {"ok": True, "output": ""}, {"ok": True, "output": 3}],
)
def test_create_output_without_a_name_is_none(monkeypatch, reply):
    monkeypatch.setattr(ipc_module, "jff_msg", lambda cmd, timeout=2.0: reply)
    assert _ipc().create_output() is None


def test_create_output_is_none_when_jff_is_unreachable(monkeypatch):
    def boom(cmd, timeout=2.0):
        raise ConnectionRefusedError("no running jff found")

    monkeypatch.setattr(ipc_module, "jff_msg", boom)
    assert _ipc().create_output() is None
