"""The popovers with the menu of a tray item, and the settings of the plugin."""

from types import SimpleNamespace as NS

import gi
import pytest

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from src.plugins.experimental.dbus.status_notifier import (  # noqa: E402
    _tray_menu,
    client,
)


def entry(entry_id, label, **more):
    return {"id": entry_id, "type": "standard", "label": label, **more}


@pytest.fixture
def menu():
    if not Gtk.init_check():
        pytest.skip("needs a display")
    button = Gtk.Button()
    events, opened = [], []
    made = _tray_menu.TrayMenu(
        button, 0, lambda *event: events.append(event), opened.append
    )
    made.events, made.opened = events, opened
    yield made
    made.destroy()


def rows(menu):
    found, row = [], menu._list.get_first_child()
    while row is not None:
        found.append(row)
        row = row.get_next_sibling()
    return found


def test_plain_label():
    assert _tray_menu.plain_label("_Quit") == "Quit"
    assert _tray_menu.plain_label("a__b") == "a_b"
    assert _tray_menu.plain_label(None) == ""


def test_an_unchanged_menu_is_not_built_again(menu):
    menu.show_layout([entry(1, "Open"), entry(2, "More", submenu=[])])
    before = rows(menu)
    submenu = menu.submenu(2)
    submenu.show_layout([entry(3, "Inner")])
    inner = rows(submenu)
    menu.show_layout([entry(1, "Open"), entry(2, "More", submenu=[entry(3, "Inner")])])
    assert rows(menu) == before and rows(submenu) == inner
    menu.show_layout([entry(1, "Open"), entry(2, "More", submenu=[entry(4, "Other")])])
    assert rows(menu) == before and rows(submenu)[0].entry_id == 4
    menu.show_layout([entry(1, "Close")])
    assert len(rows(menu)) == 1 and menu.submenu(2) is None


def test_a_click_is_told_and_a_submenu_opens(menu):
    menu.show_layout([entry(1, "Open"), entry(2, "More", submenu=[])])
    first, second = rows(menu)
    menu._list.emit("row-activated", first)
    assert menu.events[0] == (1, "clicked")
    menu._list.emit("row-activated", second)
    assert menu.opened == [menu.submenu(2)]


def test_starting_does_not_change_the_settings():
    stored = []
    handler = NS(
        get_root_setting=lambda _keys, default=None: default,
        set_root_setting=lambda *args: stored.append(args),
    )
    metadata = client.get_plugin_metadata(NS(config_handler=handler))
    assert metadata["container"] == "top-panel-center"
    assert stored == []
