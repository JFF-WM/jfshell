from src.plugins.extra.screen_recorder.screen_recorder import get_plugin_metadata


class FakeConfigHandler:
    def __init__(self, settings=None):
        self.asked = []
        self.settings = settings or {}

    def get_plugin_container(self, default_container, id):
        self.asked.append((default_container, id))
        return "bottom-panel-right", id

    def get_root_setting(self, key_path, default_value=None):
        return self.settings.get(tuple(key_path), default_value)

    def set_root_setting(self, key_path, new_value):
        self.settings[tuple(key_path)] = new_value
        return True


class FakePanel:
    def __init__(self, settings=None):
        self.config_handler = FakeConfigHandler(settings)


HIDE = ("org.jfshell.plugin.screen_recorder", "hide_in_systray")


def test_plugin_loads_without_the_encoder_so_it_can_offer_to_build_it(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    panel = FakePanel()
    meta = get_plugin_metadata(panel)
    assert meta["enabled"] is True
    assert meta["container"] == "bottom-panel-right"
    assert panel.config_handler.asked == [
        ("top-panel-systray", "org.jfshell.plugin.screen_recorder")
    ]


def test_plugin_loads_when_the_encoder_is_in_path(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/local/bin/" + name)
    panel = FakePanel()
    meta = get_plugin_metadata(panel)
    assert meta["enabled"] is True
    assert meta["container"] == "bottom-panel-right"
    assert panel.config_handler.asked == [
        ("top-panel-systray", "org.jfshell.plugin.screen_recorder")
    ]


def test_the_description_says_how_the_encoder_is_found():
    meta = get_plugin_metadata(FakePanel())
    assert "jff-desktop-encode" in meta["description"]
    assert "build" in meta["description"]


def test_plugin_starts_in_the_overflow_revealer_by_default(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    panel = FakePanel()
    get_plugin_metadata(panel)
    assert panel.config_handler.settings[HIDE] is True


def test_a_user_who_showed_the_button_keeps_it_visible():
    panel = FakePanel({HIDE: False})
    get_plugin_metadata(panel)
    assert panel.config_handler.settings[HIDE] is False


def test_the_hidden_default_is_only_written_once():
    panel = FakePanel()
    get_plugin_metadata(panel)
    panel.config_handler.settings[HIDE] = False
    get_plugin_metadata(panel)
    assert panel.config_handler.settings[HIDE] is False
