"""Names, icons and texts of the panel icons card of the Home page."""

from typing import List, Tuple

from src.plugins.experimental.control_center._icons import for_category, themed

# plugins whose own name says little to the user
KNOWN = {
    "clipboard": ("Clipboard", "clipboard"),
    "jfremote": ("Phone remote", "device-mobile"),
    "network_icon": ("Network", "network"),
    "notify_icon": ("Notifications", "bell"),
    "power_icon": ("Battery", "battery-3"),
    "universal_update": ("Updates", "download"),
    "wayaudio_icon": ("Sound", "volume"),
}


def describe(plugin_id: str, name: str) -> Tuple[str, str]:
    """What to call the icon of a plugin, and the picture for it."""
    short = plugin_id.rsplit(".", 1)[-1]
    if short in KNOWN:
        label, icon = KNOWN[short]
        return label, themed(icon)
    label = name.removesuffix(" Icon") or short.replace("_", " ").capitalize()
    return label, for_category(short)


def tooltip(label: str, shown: bool, waiting: bool) -> str:
    if not shown:
        return f"{label}: hidden, click to show it"
    if waiting:
        return f"{label}: appears when there is something to show"
    return f"{label}: shown, click to hide it"


def count_text(shown: List[bool]) -> str:
    return f"{sum(shown)} of {len(shown)} shown"
