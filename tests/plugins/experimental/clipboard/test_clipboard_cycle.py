"""Tests: the shortcut that offers the last entries at the text cursor."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.ipc.server import EventServer
from src.plugins.experimental.clipboard import clipboard_cycle as module
from src.plugins.experimental.clipboard._clipboard_helpers import Clip
from src.plugins.experimental.clipboard._cycle import as_item, choices

A = Clip(1, "the newest", time=30)
B = Clip(2, "the middle", time=20, pinned=True)
C = Clip(3, "one\ntwo", time=10)


def test_the_newest_come_first_pinned_or_not():
    assert choices([B, A, C], 2, False) == [A, B]


def test_passwords_are_left_out():
    guessed = Clip(5, "Senha@123", time=50)
    known = Clip(-1, "hunter2", time=40, expires=99)
    assert choices([guessed, known, A], 5, False) == [A]


def test_what_jff_inserts():
    assert as_item(A, True) == {"name": "the newest", "text": "the newest"}
    assert as_item(C, False) == {"name": "one  (+1 line)", "text": "one\ntwo"}


def test_what_is_pasted_instead():
    assert "text" not in as_item(C, True)
    assert "text" not in as_item(Clip(4, "x" * 5000), False)
    hidden = as_item(Clip(4, "PASSWORD=hunter2"), False)
    assert "text" not in hidden and "hunter2" not in hidden["name"]


def test_the_answer_of_jff_reaches_the_plugins():
    event = {"event": "list-picked", "index": 2, "inserted": True}
    state = {"windows": {}, "annotations": {}, "overview": False}
    assert list(EventServer._translate(event, state)) == [event]


@pytest.fixture
def plugin():
    """The plugin with everything around it replaced. ``log`` is what jff was told."""
    log, later = [], []
    client = SimpleNamespace(
        server=None,
        more_terminals="",
        copy_unfocused=lambda clip: log.append(("copy", clip.content)) or True,
    )
    settings = {"entries": 5, "pictures": False}

    class Plugin(module.get_plugin_class()):
        plugins = {"clipboard": client}
        logger = MagicMock()
        notify_send = MagicMock()

        def __init__(self):
            self.shown = self.window = self._waiting = self._to_paste = None
            self._held = False
            self.hold = True

        def setting(self, key):
            return settings[key[0]]

        def _read(self):
            return None

        def run_in_async_task(self, _what, on_finish):
            later.append(on_finish)

    it = Plugin()
    said = {"list": "", "step": ""}
    Plugin.ipc = SimpleNamespace(
        get_focused_window=lambda: {"id": 7, "app_id": "firefox"},
        pick_list=lambda items, hold: log.append(("list", len(items), hold))
        or said["list"],
        pick_list_step=lambda by: log.append(("step", by)) or said["step"],
        type_key_only=lambda key: log.append(key) or "",
    )

    def read():
        later.pop(0)([A, B, C])

    return SimpleNamespace(it=it, log=log, read=read, said=said, later=later)


def test_the_shortcut_opens_the_list_and_then_moves_on(plugin):
    plugin.it.on_press(1)
    plugin.read()
    plugin.it.on_release()
    plugin.it.on_press(1)
    assert plugin.log == [("list", 3, True), ("step", 1)]


def test_presses_while_the_history_is_read_count(plugin):
    plugin.it.on_press(1)
    plugin.it.on_press(1)
    plugin.it.on_press(1)
    plugin.read()
    assert plugin.log == [("list", 3, True), ("step", 2)]
    assert not plugin.later


def test_what_jff_inserted_is_only_copied(plugin):
    plugin.it.on_press(1)
    plugin.read()
    plugin.it.on_release()
    plugin.it._picked({"index": 1, "inserted": True})
    assert plugin.log[1:] == [("copy", "the middle")]


def test_what_it_did_not_insert_is_pasted_after_the_key_is_up(plugin):
    plugin.it.on_press(1)
    plugin.read()
    plugin.it._picked({"index": 0, "inserted": False})
    assert plugin.log[1:] == [("copy", "the newest")]
    plugin.it.on_release()
    assert plugin.log[1:] == [("copy", "the newest"), "ctrl+v"]
    plugin.it.on_release()
    assert plugin.log.count("ctrl+v") == 1


def test_nothing_happens_without_a_pick_or_for_another_list(plugin):
    plugin.it._picked({"index": 0, "inserted": False})
    plugin.it.on_press(1)
    plugin.read()
    plugin.it._picked({"index": None, "inserted": False})
    assert plugin.log == [("list", 3, True)]


def test_a_closed_list_is_opened_again(plugin):
    plugin.it.on_press(1)
    plugin.read()
    plugin.said["step"] = "no list is open"
    plugin.it.on_press(1)
    plugin.read()
    assert plugin.log == [("list", 3, True), ("step", 1), ("list", 3, True)]


def test_an_old_jff_is_told_in_words(plugin):
    plugin.said["list"] = '"x" is not a window id'
    plugin.it.on_press(1)
    plugin.read()
    assert "restart jff" in plugin.it.notify_send.call_args[0][1]
    assert plugin.it.shown is None
