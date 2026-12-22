"""Plugins that got a new name, so that a config.kdl with the old one keeps working."""

from typing import Any, Dict

PREFIX = "org.jfshell.plugin."
RENAMED = {"focused_app_icon": "window_title"}


def apply_renames(config: Dict[str, Any]) -> bool:
    """Moves the settings and the on/off state to the new names; True if any moved."""
    changed = False
    plugins = config.get("plugins")
    for old, new in RENAMED.items():
        section = config.pop(PREFIX + old, None)
        if section is not None:
            config.setdefault(PREFIX + new, section)
            changed = True
        disabled = plugins.get("disabled") if isinstance(plugins, dict) else None
        if isinstance(disabled, list) and old in disabled:
            plugins["disabled"] = sorted({new if n == old else n for n in disabled})
            changed = True
    return changed
