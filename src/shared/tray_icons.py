"""Tabler icons for the panel buttons, so that they do not depend on the icon theme.

Plugins go on naming theme icons; what their button shows is translated here,
also when a state (volume, signal, battery...) changes it later.
"""

from __future__ import annotations

import re
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[2] / "resources" / "icons" / "tabler"

# the icon of each plugin, whatever theme icon it asks for
PLUGINS = {
    "bluetooth": "bluetooth",
    "clipboard": "clipboard",
    "jfremote": "device-mobile",
    "monitor_devices": "usb",
    "network_icon": "network",
    "notes": "note",
    "notify_icon": "bell",
    "overflow_indicator": "dots",
    "power_icon": "battery",
    "screen_recorder": "video",
    "system_monitor": "chart-line",
    "universal_update": "download",
    "wayaudio_icon": "volume",
}

# icons that tell a state, by theme name; the first match wins
_STATES = (
    (r"audio-volume-muted", "volume-off"),
    (r"audio-volume-(low|medium)", "volume-2"),
    (r"audio-volume", "volume"),
    (r"network-wireless.*(disconnected|offline|none)", "wifi-off"),
    (r"network-wireless-signal-good", "wifi-2"),
    (r"network-wireless-signal-ok", "wifi-1"),
    (r"network-wireless-signal-weak", "wifi-0"),
    (r"^wifi$|network-wireless", "wifi"),
    (r"network-wired.*disconnected", "plug-connected-x"),
    (r"bluetooth.*disabled", "bluetooth-off"),
    (r"bluetooth", "bluetooth"),
    (r"notifications?-disabled", "bell-off"),
    (r"notifications?-new", "bell-ringing"),
    (r"notifications?(-symbolic)?$", "bell"),
    (r"media-record", "player-record"),
    (r"media-playback-stop", "player-stop"),
    (r"dialog-warning", "alert-triangle"),
    (r"view-more", "dots"),
    (r"arrow-right", "chevron-right"),
)


def _battery(name: str) -> str:
    if "-charging" in name:
        return "battery-charging"
    words = {"full": 100, "good": 70, "low": 30, "caution": 10, "empty": 0}
    level = re.search(r"-level-(\d+)", name)
    if level:
        percent = int(level.group(1))
    else:
        percent = next((p for word, p in words.items() if f"-{word}" in name), None)
    if percent is None:
        return "battery"
    steps = ((80, "battery-4"), (55, "battery-3"), (30, "battery-2"), (10, "battery-1"))
    return next((icon for low, icon in steps if percent >= low), "battery")


def translate(name: str | None, plugin: str) -> str | None:
    """The Tabler icon that replaces the theme icon ``name``, None to keep it."""
    if not name or name.startswith("tabler-"):
        return None
    if plugin not in PLUGINS and not name.endswith("-symbolic"):
        return None
    if name.startswith("battery"):
        icon = _battery(name)
    else:
        icon = next((i for pattern, i in _STATES if re.search(pattern, name)), None)
    icon = icon or PLUGINS.get(plugin)
    return f"tabler-{icon}-symbolic" if icon else None


def apply(widget, plugin_id: str, container: str) -> None:
    """Translates the icons of a panel widget of ``plugin_id``, now and later."""
    from gi.repository import Gdk, Gtk  # pyright: ignore

    plugin = plugin_id.split(".")[-1]
    if plugin not in PLUGINS and "systray" not in str(container):
        return

    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())  # pyright: ignore
    if str(DIRECTORY) not in (theme.get_search_path() or []):
        theme.add_search_path(str(DIRECTORY))

    def swap(image, *_) -> None:
        icon = translate(image.get_icon_name(), plugin)
        if icon:
            image.set_from_icon_name(icon)

    def watch(node, signal, callback) -> None:
        if not getattr(node, "_tray_icons_watched", False):
            node._tray_icons_watched = True
            node.connect(signal, callback)

    def walk(node) -> None:
        # popovers and revealed boxes hold other things than the button's icon
        if node is None or isinstance(node, (Gtk.Popover, Gtk.Revealer)):
            return
        if isinstance(node, Gtk.Image):
            swap(node)
            watch(node, "notify::icon-name", swap)
            return
        if isinstance(node, Gtk.Button):
            watch(node, "notify::child", lambda button, _: walk(button.get_child()))
        child = node.get_first_child()
        while child is not None:
            walk(child)
            child = child.get_next_sibling()

    walk(widget)
