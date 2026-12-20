import logging
from types import SimpleNamespace

from src.core.plugin_loader.helper import PluginLoaderHelpers


class _Config:
    def __init__(self, mode):
        self.mode = mode

    def get_root_setting(self, path, default=None):
        return self.mode if tuple(path) == ("org.jfshell.panel", "mode") else default


def _helpers(mode):
    panel = SimpleNamespace(
        logger=logging.getLogger("test"), config_handler=_Config(mode)
    )
    return PluginLoaderHelpers(panel, SimpleNamespace())


def _deps(mode, container, deps):
    meta = {"id": "org.jfshell.plugin.example", "container": container, "deps": deps}
    return _helpers(mode)._resolve_dynamic_deps(meta)


def test_classic_top_container_waits_for_the_top_panel():
    assert _deps("classic", "top-panel-right", ["css_generator"]) == [
        "css_generator",
        "top_panel",
    ]


def test_classic_bottom_container_waits_for_the_bottom_panel():
    assert _deps("classic", "bottom-panel-center", ["x"]) == ["x", "bottom_panel"]


def test_single_container_waits_for_the_single_panel():
    assert _deps("single", "single-panel-clock", ["x"]) == ["x", "single_panel"]


def test_single_mode_sends_classic_containers_to_the_single_panel():
    assert _deps("single", "top-panel-systray", ["x"]) == ["x", "single_panel"]
    assert _deps("single", "bottom-panel-center", ["x"]) == ["x", "single_panel"]


def test_single_mode_replaces_explicit_classic_panel_deps_once():
    deps = _deps("single", "top-panel-right", ["top_panel", "bottom_panel", "x"])
    assert deps == ["single_panel", "x"]


def test_classic_mode_keeps_explicit_deps_untouched():
    assert _deps("classic", "background", ["top_panel", "x"]) == ["top_panel", "x"]


def test_core_panels_keep_their_own_deps():
    meta = {"id": "org.jfshell.plugin.single_panel", "deps": ["event_manager"]}
    assert _helpers("single")._resolve_dynamic_deps(meta) == ["event_manager"]


def test_every_single_container_has_a_target_box():
    mapping = _helpers("single").position_mapping
    for name in ("", "-start", "-center", "-end", "-systray", "-buttons", "-clock", "-show-desktop"):
        assert f"single-panel{name}" in mapping
