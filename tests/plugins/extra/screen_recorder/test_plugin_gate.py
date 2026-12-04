from src.plugins.extra.screen_recorder.screen_recorder import get_plugin_metadata


class FakeConfigHandler:
    def __init__(self):
        self.asked = []

    def get_plugin_container(self, default_container, id):
        self.asked.append((default_container, id))
        return "bottom-panel-right", id


class FakePanel:
    def __init__(self):
        self.config_handler = FakeConfigHandler()


def test_plugin_does_not_load_without_the_encoder(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    panel = FakePanel()
    meta = get_plugin_metadata(panel)
    assert meta["enabled"] is False
    assert meta["id"] == "org.jfshell.plugin.screen_recorder"
    assert panel.config_handler.asked == []


def test_plugin_loads_when_the_encoder_is_in_path(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/local/bin/" + name)
    panel = FakePanel()
    meta = get_plugin_metadata(panel)
    assert meta["enabled"] is True
    assert meta["container"] == "bottom-panel-right"
    assert panel.config_handler.asked == [
        ("top-panel-systray", "org.jfshell.plugin.screen_recorder")
    ]


def test_the_encoder_is_looked_up_by_its_helper_name(monkeypatch):
    names = []
    monkeypatch.setattr("shutil.which", lambda name: names.append(name))
    get_plugin_metadata(FakePanel())
    assert names == ["jff-desktop-encode"]
