"""The Tabler icons of the settings window (resources/icons/tabler)."""

from __future__ import annotations

from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[4] / "resources" / "icons" / "tabler"
# GTK only recolours the icons when they sit in an icon-theme layout below it

# category of the sidebar -> Tabler icon
_CATEGORIES = {
    "theme": "palette",
    "org.jfshell.panel": "layout-navbar",
    "advanced_volume": "volume",
    "app_launcher": "apps",
    "bluetooth": "bluetooth",
    "calendar": "calendar",
    "clipboard": "clipboard",
    "clipboard_cycle": "repeat",
    "clipboard_server": "clipboard-data",
    "clock": "clock",
    "css_generator": "brush",
    "custom_menu": "menu-2",
    "desktop": "device-desktop",
    "dock_taskbar": "layout-bottombar",
    "dockbar": "layout-bottombar",
    "folders": "folder",
    "global_menu": "world",
    "global_shortcuts": "keyboard",
    "hdr": "sun-high",
    "hide_panels": "eye-off",
    "home": "home",
    "jfremote": "device-mobile",
    "live_spot": "bulb",
    "monitor_devices": "device-desktop-analytics",
    "mullvad": "shield-lock",
    "network_icon": "network",
    "network_manager": "network",
    "notes": "note",
    "notify_client": "bell",
    "notify_server_ui": "bell-ringing",
    "now_playing": "player-play",
    "on_output_connect": "plug",
    "overflow_indicator": "stack-2",
    "overview": "layout-grid",
    "overview_only_panels": "layout-dashboard",
    "plugin_sync": "refresh",
    "plugins": "apps-off",
    "popover_helper_demo": "bulb",
    "power": "power",
    "power_icon": "battery-3",
    "screen_recorder": "video",
    "screenshot": "screenshot",
    "settings_demo": "settings-automation",
    "system_monitor": "chart-line",
    "universal_update": "download",
    "volume_scroll": "mouse",
    "weather": "cloud",
    "window_title": "app-window",
}

# for plugins not listed above, by a word of their name
_WORDS = {
    "audio": "microphone",
    "volume": "volume",
    "network": "network",
    "vpn": "shield-lock",
    "wifi": "wifi",
    "screenshot": "screenshot",
    "night": "moon",
    "lock": "lock",
    "workspace": "layout-grid",
    "notify": "bell",
    "switcher": "arrows-exchange",
}


def themed(icon: str) -> str:
    """The name GTK knows a Tabler icon by; "-symbolic" makes it follow the theme."""
    return f"tabler-{icon}-symbolic"


def for_category(ui_key: str) -> str:
    icon = _CATEGORIES.get(ui_key)
    if icon is None:
        name = ui_key.lower()
        icon = next((i for word, i in _WORDS.items() if word in name), "puzzle")
    return themed(icon)
