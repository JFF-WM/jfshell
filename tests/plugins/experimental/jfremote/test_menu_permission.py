"""Tests: the per-phone menu check buttons of the jfremote plugin (GTK stubbed)."""

import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_PLUGIN = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "plugins"
    / "experimental"
    / "jfremote.py"
)


@pytest.fixture
def plugin_cls(monkeypatch):
    class BasePlugin:
        def __init__(self, *args, **kwargs):
            pass

    gi = types.ModuleType("gi")
    repo = types.ModuleType("gi.repository")
    for name in ("Gdk", "GdkPixbuf", "Gio", "GLib"):
        setattr(repo, name, MagicMock())
    gi.repository = repo
    base = types.ModuleType("src.plugins.core._base")
    base.BasePlugin = BasePlugin
    for name, module in (
        ("gi", gi),
        ("gi.repository", repo),
        ("src.plugins.core._base", base),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("jfremote_plugin_under_test", _PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.get_plugin_class()


def _plugin(plugin_cls):
    plugin = object.__new__(plugin_cls)
    plugin.gtk = MagicMock()
    plugin._menu_signature = None
    plugin.device_menu_box = MagicMock()
    plugin._clear_box = MagicMock()
    plugin.devices = []
    return plugin


def _device(plugin_cls, **kw):
    device_cls = plugin_cls.__init__.__globals__.get("PairedDevice") or next(
        c.cell_contents
        for c in plugin_cls.__init__.__closure__
        if getattr(c.cell_contents, "__name__", "") == "PairedDevice"
    )
    base = dict(
        device_id="aaaa1111",
        name="Pixel",
        permissions="control",
        last_seen=0.0,
        last_ip="-",
        created=0.0,
    )
    base.update(kw)
    return device_cls(**base)


def test_a_phone_has_no_menu_unless_the_server_says_so(plugin_cls):
    assert _device(plugin_cls).menu is False


def test_check_button_follows_the_phone(plugin_cls):
    plugin = _plugin(plugin_cls)
    plugin.devices = [_device(plugin_cls, menu=True)]
    plugin._render_device_menu()
    chk = plugin.gtk.CheckButton.new_with_label.return_value
    chk.set_active.assert_called_once_with(True)
    plugin.device_menu_box.append.assert_called_once_with(chk)


def test_unchanged_phones_are_not_rebuilt(plugin_cls):
    plugin = _plugin(plugin_cls)
    plugin.devices = [_device(plugin_cls)]
    plugin._render_device_menu()
    plugin._render_device_menu()
    assert plugin._clear_box.call_count == 1
    plugin.devices = [_device(plugin_cls, menu=True)]
    plugin._render_device_menu()
    assert plugin._clear_box.call_count == 2


def test_toggling_posts_the_choice_and_forces_a_rebuild(plugin_cls):
    plugin = _plugin(plugin_cls)
    plugin._post_and_notify = MagicMock()
    plugin._menu_signature = ("stale",)
    plugin._set_device_menu("aaaa1111", "Pixel", True)
    plugin._post_and_notify.assert_called_once_with(
        "/api/devices/aaaa1111/menu", {"allowed": True}, "Pixel: menu allowed."
    )
    assert plugin._menu_signature is None
    plugin._set_device_menu("aaaa1111", "Pixel", False)
    assert plugin._post_and_notify.call_args.args[1] == {"allowed": False}


def test_view_only_phone_gets_an_explaining_tooltip(plugin_cls):
    plugin = _plugin(plugin_cls)
    plugin.devices = [_device(plugin_cls, permissions="view")]
    plugin._render_device_menu()
    chk = plugin.gtk.CheckButton.new_with_label.return_value
    chk.set_tooltip_text.assert_called_once()
