from types import SimpleNamespace

from src.plugins.essential.show_desktop.show_desktop import get_plugin_metadata

ID = "org.jfshell.plugin.show_desktop"


class _Config:
    def __init__(self, mode, stored_container=None):
        self.mode = mode
        self.stored_container = stored_container
        self.written = []

    def get_root_setting(self, path, default=None):
        if tuple(path) == ("org.jfshell.panel", "mode"):
            return self.mode
        if tuple(path) == (ID, "container") and self.stored_container:
            return self.stored_container
        return default

    def set_root_setting(self, path, value):
        self.written.append((tuple(path), value))
        return True


def _meta(mode, stored_container=None):
    config = _Config(mode, stored_container)
    return get_plugin_metadata(SimpleNamespace(config_handler=config)), config


def test_single_mode_uses_the_last_slot_of_the_panel():
    meta, _ = _meta("single")
    assert meta["id"] == ID
    assert meta["container"] == "single-panel-show-desktop"


def test_single_mode_ignores_a_container_stored_for_the_old_button():
    meta, _ = _meta("single", "single-panel-buttons")
    assert meta["container"] == "single-panel-show-desktop"


def test_classic_mode_has_no_button():
    meta, _ = _meta("classic")
    assert meta["container"] == "background"


def test_the_container_is_never_stored():
    for mode in ("single", "classic"):
        _, config = _meta(mode)
        assert config.written == []
