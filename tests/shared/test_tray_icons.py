import pytest

from src.shared import tray_icons
from src.shared.tray_icons import translate

ICONS = tray_icons.DIRECTORY / "hicolor/scalable/actions"


@pytest.mark.parametrize(
    "name, plugin, icon",
    [
        ("audio-volume-muted-symbolic", "wayaudio_icon", "volume-off"),
        ("audio-volume-high-symbolic", "wayaudio_icon", "volume"),
        ("network-wireless-signal-weak-symbolic", "network_icon", "wifi-0"),
        ("network-wireless-disconnected-symbolic", "network_icon", "wifi-off"),
        ("gnome-dev-network-symbolic", "network_icon", "network"),
        ("battery-level-60-symbolic", "power_icon", "battery-3"),
        ("battery-caution-charging-symbolic", "power_icon", "battery-charging"),
        ("notifications-disabled-symbolic", "notify_icon", "bell-off"),
        ("media-playback-stop-symbolic", "screen_recorder", "player-stop"),
        # whatever the theme or the config chose for a plugin
        ("ymuse-replace-queue-symbolic", "notes", "note"),
        ("org.gnome.clipboard", "clipboard", "clipboard"),
    ],
)
def test_translate(name, plugin, icon):
    assert translate(name, plugin) == f"tabler-{icon}-symbolic"


def test_unknown_icons_are_kept():
    assert translate("firefox", "dock_taskbar") is None
    assert translate("my-own-symbolic", "third_party") is None
    assert translate("tabler-star-symbolic", "notes") is None


def test_every_icon_is_bundled():
    icons = {*tray_icons.PLUGINS.values(), *(i for _, i in tray_icons._STATES)}
    icons |= {tray_icons._battery(f"battery-level-{n}") for n in range(0, 101, 5)}
    icons |= {"battery", "battery-charging"}
    assert [i for i in icons if not (ICONS / f"tabler-{i}-symbolic.svg").is_file()] == []
