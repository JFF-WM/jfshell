from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.plugins.essential import on_output_connect as module


class Monitor:
    def __init__(self, name):
        self.name = name

    def get_connector(self):
        return self.name


@pytest.fixture
def mover(monkeypatch):
    """The plugin with ``plug(*names)`` for the monitors that are on; ``shown``
    is where the panel is."""
    connected = {}
    from src.core import create_panel

    monkeypatch.setattr(create_panel, "get_monitor_info", lambda: dict(connected))
    monkeypatch.setattr(create_panel.sys, "argv", ["main.py"])
    cls = module.get_plugin_class()
    panel = object()
    places = {}
    config = {}

    class Mover(cls):
        top_panel = bottom_panel = panel
        logger = MagicMock()
        glib = MagicMock()
        layer_shell = SimpleNamespace(
            get_monitor=places.get, set_monitor=places.__setitem__
        )
        config_handler = SimpleNamespace(
            config_data=config,
            get_root_setting=lambda path, default: (
                config.get(path[0], {}).get("primary_output", {}).get("name", default)
            ),
        )

        def __init__(self):
            self._update_id = self._tries = self.delay_ms = 0
            self._home = None

        def start(self, *names, default=None):
            if default:
                config["org.jfshell.panel"] = {"primary_output": {"name": default}}
            self.plug(*names)
            self._home = self._name_of(self._configured())

        def plug(self, *names):
            connected.clear()
            connected.update({n: {"monitor": Monitor(n)} for n in names})
            self._update()

        @property
        def shown(self):
            return places[panel].get_connector()

    return Mover()


def test_back_on_the_default_monitor_when_it_is_on_again(mover):
    mover.start("DP-1", "HDMI-A-1", default="DP-1")
    mover.plug("HDMI-A-1")
    assert mover.shown == "HDMI-A-1"
    mover.plug("HDMI-A-1", "DP-1")
    assert mover.shown == "DP-1"


def test_without_a_default_it_goes_back_where_it_started(mover):
    mover.start("DP-1", "HDMI-A-1")
    mover.plug("HDMI-A-1")
    mover.plug("HDMI-A-1", "DP-1")
    assert mover.shown == "DP-1"


def test_another_monitor_does_not_take_the_panel(mover):
    mover.start("DP-1", default="DP-1")
    mover.plug("HDMI-A-1", "DP-1")
    assert mover.shown == "DP-1"


def test_it_waits_for_the_name_of_a_new_monitor(mover):
    mover.start("HDMI-A-1", default="DP-1")
    mover.plug("HDMI-A-1", None)
    assert mover.shown == "HDMI-A-1"
    mover.glib.timeout_add.assert_called_once()
