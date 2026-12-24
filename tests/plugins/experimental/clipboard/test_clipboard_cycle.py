from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.plugins.experimental.clipboard import clipboard_cycle as module
from src.plugins.experimental.clipboard._clipboard_helpers import Clip
from src.plugins.experimental.clipboard._cycle import Cycle, choices, undo_key
from src.plugins.experimental.clipboard._cycle_strip import visible

A = Clip(1, "the newest", time=30)
B = Clip(2, "the middle", time=20, pinned=True)
C = Clip(3, "the oldest", time=10)


def test_the_newest_come_first_pinned_or_not():
    assert choices([B, A, C], 2, False, False) == [A, B]


def test_passwords_are_left_out():
    secret = Clip(-1, "hunter2", time=40, expires=99)
    assert choices([secret, A], 5, False, False) == [A]


def test_a_terminal_only_gets_what_can_be_taken_back():
    lines = Clip(4, "one\ntwo", time=40)
    long = Clip(5, "x" * 500, time=50)
    assert choices([lines, long, A], 5, False, True) == [A]
    assert choices([lines, long, A], 5, False, False) == [long, lines, A]


def test_a_terminal_deletes_instead_of_undoing():
    assert undo_key(A, "firefox") == ("ctrl+z", 1)
    assert undo_key(A, "kitty") == ("BackSpace", 10)
    assert undo_key(A, "my.shell", "my.shell") == ("BackSpace", 10)


def test_a_word_is_deleted_because_gtk_joins_it_to_the_one_before():
    assert undo_key(Clip(6, "word"), "gedit") == ("BackSpace", 4)
    assert undo_key(Clip(6, "👍🏽"), "gedit") == ("ctrl+z", 1)
    assert undo_key(Clip(6, "w" * 500), "gedit") == ("ctrl+z", 1)


def test_it_goes_round_both_ways():
    cycle = Cycle([A, B, C], {})
    assert [cycle.step(1) for _ in range(4)] == [A, B, C, A]
    assert cycle.step(-1) is C
    assert Cycle([A, B, C], {}).step(-1) is C


def test_the_strip_keeps_the_marked_entry_in_view():
    assert list(visible(3, 0)) == [0, 1, 2]
    assert list(visible(20, 10)) == [7, 8, 9, 10, 11, 12]
    assert list(visible(20, 19)) == [14, 15, 16, 17, 18, 19]


@pytest.fixture
def plugin(monkeypatch):
    """The plugin with everything around it replaced. ``log`` is what happened."""
    log = []
    cls = module.get_plugin_class()
    window = {"id": 7, "app_id": "firefox"}
    server = SimpleNamespace(
        hold_order=lambda texts: log.append(("hold", len(texts))),
        touch_item=lambda text: ("touch", text),
        get_items=None,
        _changed=lambda: None,
    )
    client = SimpleNamespace(
        server=server,
        more_terminals="",
        copy_unfocused=lambda clip: log.append(("copy", clip.content)) or True,
    )
    later = []
    settings = {"entries": 5, "pictures": False, "seconds": 2}

    class Plugin(cls):
        plugins = {"clipboard": client}
        ipc = SimpleNamespace(
            get_focused_window=lambda: window,
            type_key_only=lambda key, _times: log.append(key) or "",
        )
        logger = MagicMock()

        def __init__(self):
            self.cycle = self.strip = None
            self._loading = self._held = self._undoing = False
            self._end_source = 0
            self.strip = MagicMock()

        def setting(self, key):
            return settings[key[0]]

        def _read(self):
            return "items"

        def run_in_async_task(self, what, on_finish=None):
            if what == "items":
                later.append(lambda: on_finish([A, B, C]))
            else:
                log.append(what)

    plugin = Plugin()
    glib = SimpleNamespace(
        timeout_add=lambda ms, call: later.append(call) or 1 if ms == 60 else 5,
        source_remove=lambda _source: None,
    )
    for method in (cls._paste, cls._end_later, cls._end):
        for cell in method.__closure__ or ():
            if getattr(cell.cell_contents, "__name__", "").endswith("GLib"):
                cell.cell_contents = glib

    def run():
        while later:
            later.pop(0)()

    return SimpleNamespace(it=plugin, log=log, run=run, window=window)


def _tap(plugin):
    plugin.it.on_press(1)
    plugin.run()
    plugin.it.on_release()
    plugin.run()


def test_each_use_takes_back_the_last_one(plugin):
    _tap(plugin)
    _tap(plugin)
    _tap(plugin)
    assert plugin.log == [
        ("hold", 3),
        ("copy", "the newest"),
        "ctrl+v",
        ("copy", "the middle"),
        "ctrl+z",
        "ctrl+v",
        ("copy", "the oldest"),
        "ctrl+z",
        "ctrl+v",
    ]


def test_it_pastes_when_the_history_is_read_after_the_release(plugin):
    plugin.it.on_press(1)
    plugin.it.on_release()
    assert "ctrl+v" not in plugin.log
    plugin.run()
    assert plugin.log[-1] == "ctrl+v"


def test_pressed_again_while_undoing_it_pastes_only_the_last(plugin):
    _tap(plugin)
    plugin.it.on_press(1)
    plugin.it.on_release()
    plugin.it.on_press(1)
    plugin.run()
    plugin.it.on_release()
    assert plugin.log[3:] == [("copy", "the middle"), "ctrl+z", ("copy", "the oldest"), "ctrl+v"]


def test_another_window_starts_over_and_nothing_is_undone_there(plugin):
    _tap(plugin)
    plugin.window = plugin.it.ipc.get_focused_window
    plugin.it.ipc.get_focused_window = lambda: {"id": 8, "app_id": "gedit"}
    _tap(plugin)
    assert "ctrl+z" not in plugin.log
    assert plugin.log[3:] == [
        ("hold", 0),
        ("touch", "the newest"),
        ("hold", 3),
        ("copy", "the newest"),
        "ctrl+v",
    ]


def test_the_last_one_becomes_the_newest_when_the_time_is_up(plugin):
    _tap(plugin)
    _tap(plugin)
    plugin.it._time_is_up()
    assert plugin.log[-2:] == [("hold", 0), ("touch", "the middle")]
    assert plugin.it.cycle is None
