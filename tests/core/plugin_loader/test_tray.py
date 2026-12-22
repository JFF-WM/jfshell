"""Tests: hiding and showing the icons of the tray (tray.py)."""

from types import SimpleNamespace

import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
except ValueError:
    pytest.skip("GTK 4 is not installed", allow_module_level=True)
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check():
    pytest.skip("needs a display", allow_module_level=True)

from src.core.plugin_loader.tray import TrayIcons  # noqa: E402

NETWORK = "org.jfshell.plugin.network_icon"


class Config(dict):
    def get_root_setting(self, path, default=None):
        return self.get(tuple(path), default)

    def set_root_setting(self, path, value):
        self[tuple(path)] = value


def tray(**config):
    settings = Config({(NETWORK, key): value for key, value in config.items()})
    box = Gtk.Box()
    panel = SimpleNamespace(config_handler=settings, single_panel_box_systray=box)
    icons = TrayIcons(panel)
    flow, button = Gtk.FlowBox(), Gtk.Button()
    flow.append(button)
    box.append(icons.add(NETWORK, flow))
    return icons, settings, flow, button


def test_which_boxes_are_the_tray():
    icons = tray()[0]
    assert icons.holds(icons.panel.single_panel_box_systray)
    assert not icons.holds(Gtk.Box())
    assert not icons.holds(None)


def test_the_choice_is_read_at_the_start():
    assert tray()[0].is_shown(NETWORK)
    assert not tray(hide_in_systray=True)[0].is_shown(NETWORK)


def test_hiding_is_kept_whatever_the_plugin_does():
    icons, settings, flow, button = tray()
    icons.set_shown(NETWORK, False)
    assert settings[(NETWORK, "hide_in_systray")] is True
    flow.set_visible(True)
    button.set_visible(True)
    assert not icons.is_shown(NETWORK)
    icons.set_shown(NETWORK, True)
    assert icons.is_shown(NETWORK)
    assert settings[(NETWORK, "hide_in_systray")] is False


def test_a_plugin_with_nothing_to_show():
    icons, _, _, button = tray()
    assert not icons.is_waiting(NETWORK)
    button.set_visible(False)
    assert icons.is_waiting(NETWORK)
    assert icons.is_shown(NETWORK)


def test_a_hidden_icon_that_is_needed():
    icons, settings, _, _ = tray(hide_in_systray=True)
    slot = icons.slots[NETWORK]
    icons.set_needed(NETWORK, True)
    assert slot.get_visible()
    assert not icons.is_shown(NETWORK)
    assert settings[(NETWORK, "hide_in_systray")] is True
    icons.set_needed(NETWORK, False)
    assert not slot.get_visible()
    icons.set_needed("not.in.the.tray", True)
