"""Names, icons and texts of the panel icons card of the Home page."""

from typing import List, Tuple

from src.plugins.experimental.control_center._icons import for_category, themed
from src.shared.i18n import tr

# plugins whose own name says little to the user
KNOWN = {
    "clipboard": (tr("Clipboard"), "clipboard"),
    "jfremote": (tr("Phone remote"), "device-mobile"),
    "network_icon": (tr("Network"), "network"),
    "notify_icon": (tr("Notifications"), "bell"),
    "power_icon": (tr("Battery"), "battery-3"),
    "universal_update": (tr("Updates"), "download"),
    "wayaudio_icon": (tr("Sound"), "volume"),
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
        return tr("{label}: hidden, click to show it", label=label)
    if waiting:
        return tr("{label}: appears when there is something to show", label=label)
    return tr("{label}: shown, click to hide it", label=label)


def count_text(shown: List[bool]) -> str:
    return tr("{count} of {count2} shown", count=sum(shown), count2=len(shown))
