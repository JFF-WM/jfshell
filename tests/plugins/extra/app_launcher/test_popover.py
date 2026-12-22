"""Tests: opening and closing the launcher."""

from unittest.mock import MagicMock

import pytest

pytest.importorskip("gi")
pytest.importorskip("distro")
pytest.importorskip("lazy_loader")
pytest.importorskip("rapidfuzz")

from src.plugins.extra.app_launcher.app_launcher import get_plugin_class  # noqa: E402


def test_the_panel_still_takes_keys_after_closing():
    plugin = MagicMock(search_timeout_id=None)
    get_plugin_class().popover_is_closed(plugin)
    plugin.set_keyboard_on_demand.assert_not_called()
    plugin.panel_window.set_focus.assert_called_once_with(None)


def test_closing_drops_the_flathub_search_that_waits():
    plugin = MagicMock(search_timeout_id=7)
    get_plugin_class().popover_is_closed(plugin)
    plugin.glib.source_remove.assert_called_once_with(7)
    assert plugin.search_timeout_id is None
