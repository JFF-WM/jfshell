"""Tests: the "Send to Output" rows of the dock menu (no GTK needed)."""

import importlib.util
import sys
import types
from pathlib import Path

_DIR = Path(__file__).resolve().parents[4] / "src" / "plugins" / "essential" / "dock_taskbar"
_PKG = "dock_taskbar_menu_outputs_under_test"

_pkg = types.ModuleType(_PKG)
_pkg.__path__ = [str(_DIR)]
sys.modules[_PKG] = _pkg
_audio = types.ModuleType(f"{_PKG}._audio")
_audio.DockTaskbarAudio = type("DockTaskbarAudio", (), {"close": lambda self: None})
sys.modules[f"{_PKG}._audio"] = _audio
_spec = importlib.util.spec_from_file_location(f"{_PKG}._menu", _DIR / "_menu.py")
menu = importlib.util.module_from_spec(_spec)
sys.modules[f"{_PKG}._menu"] = menu
_spec.loader.exec_module(menu)


class FakeIpc:
    def __init__(self, new_output="TRANSIENT-0"):
        self.new_output = new_output
        self.moves = []
        self.created = []

    def move_window_to_monitor(self, vid, target):
        self.moves.append((vid, target))
        return True

    def create_output(self, width, height):
        self.created.append((width, height))
        return self.new_output


def _menu(ipc):
    return menu.DockTaskbarMenu(types.SimpleNamespace(ipc=ipc))


def test_send_moves_every_window_to_the_output():
    ipc = FakeIpc()
    _menu(ipc)._send([4, 9], "DP-2")
    assert ipc.moves == [(4, "DP-2"), (9, "DP-2")]


def test_new_output_is_created_at_1920x1080_and_gets_the_windows():
    ipc = FakeIpc()
    _menu(ipc)._send_to_new([4, 9])
    assert ipc.created == [(1920, 1080)]
    assert ipc.moves == [(4, "TRANSIENT-0"), (9, "TRANSIENT-0")]


def test_failed_output_creation_moves_nothing():
    ipc = FakeIpc(new_output=None)
    _menu(ipc)._send_to_new([4])
    assert ipc.created == [(1920, 1080)]
    assert ipc.moves == []


def test_send_row_stays_open_and_is_a_single_row():
    m = _menu(FakeIpc())
    calls = []
    m._row = lambda label, icon, cb, keep_open=False, end="": calls.append((label, keep_open)) or label
    rows = m._send_rows([(1, {"output": "DP-1"}), (2, {"output": "DP-2"})])
    assert rows == ["Send to output"]
    assert calls == [("Send to output", True)]
