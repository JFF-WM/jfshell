"""The colours of jff in the generated stylesheet."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "src/plugins/core/css_generator/css_generator.py"
NAMES = (
    "base surface raised border text text-dim accent on-accent success warning error"
).split()


def reply(mode="dark", accent="#6b9bf5"):
    dark = {**dict.fromkeys(NAMES, "#101010"), "text": "#f0f0f0", "accent": accent}
    light = {**dict.fromkeys(NAMES, "#eeeeee"), "text": "#111111", "accent": "#2857bd"}
    return {"mode": mode, "dark": dark, "light": light}


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    settings = {"default": "os-dark"}

    class Base:
        def __init__(self, _panel):
            self.path_handler = NS(
                get_config_dir=lambda: tmp_path,
                get_data_dir=lambda: tmp_path,
                get_root_path=lambda: ROOT,
                get_data_path=lambda *parts: ROOT.joinpath(*parts),
            )
            self._config_handler = NS(
                get_root_setting=lambda keys, default=None: (
                    settings if len(keys) == 2 else settings.get(keys[2], default)
                ),
                set_root_setting=lambda keys, value: settings.update({keys[2]: value}),
            )
            self.logger = MagicMock()
            self.glib = MagicMock()
            self.os = __import__("os")
            self.plugin_loader = NS(plugins={})
            self.plugins = {}
            self.ipc = NS(get_theme=reply)

        def setting(self, _key):
            return ["Inter"]

        def run_in_thread(self, job):
            job()

        def schedule_in_gtk_thread(self, func, *args):
            func(*args)

    monkeypatch.setitem(sys.modules, "src.plugins.core._base", NS(BasePlugin=Base))
    spec = importlib.util.spec_from_file_location("css_generator_tested", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    made = module.get_plugin_class()(None)
    made._follow_desktop = made._apply_mode_to_widgets = lambda: None
    made.settings = settings
    made.css = lambda: (tmp_path / "jfshell-styles.css").read_text()
    return made


def test_the_colours_of_jff_come_after_the_theme(plugin):
    plugin.on_start()
    css = plugin.css()
    assert css.index("os-dark.css") < css.index("--theme-status-accent: #6b9bf5")


def test_without_a_theme_from_jff_nothing_changes(plugin):
    plugin.ipc.get_theme = lambda: None
    plugin.on_start()
    assert not plugin.has_jff_theme()
    assert "jff's theme" not in plugin.css()


def test_it_can_be_turned_off_and_on(plugin):
    plugin.on_start()
    plugin.follow_jff(False)
    assert "jff's theme" not in plugin.css()
    plugin.follow_jff(True)
    assert "jff's theme" in plugin.css()


def test_a_reload_of_jff_shows_its_new_colours(plugin):
    plugin.on_start()
    plugin.ipc.get_theme = lambda: reply(accent="#ff0000")
    plugin._on_jff_reloaded({})
    assert "--theme-status-accent: #ff0000" in plugin.css()
    plugin.ipc.get_theme = lambda: None
    plugin._on_jff_reloaded({})
    assert "--theme-status-accent: #ff0000" in plugin.css()


def test_the_panel_follows_the_mode_of_jff_when_it_changes(plugin):
    plugin.on_start()
    plugin.ipc.get_theme = lambda: reply("light")
    plugin._on_jff_reloaded({})
    assert plugin.mode() == "light"
    assert "--theme-status-accent: #2857bd" in plugin.css()


def test_the_mode_of_the_panel_picks_the_palette(plugin):
    plugin.on_start()
    plugin.set_mode("light", tell_desktop=False)
    assert "--theme-status-accent: #2857bd" in plugin.css()
    plugin._on_jff_reloaded({})
    assert plugin.mode() == "light"
