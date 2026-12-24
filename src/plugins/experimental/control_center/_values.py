"""Plain-Python helpers of the Control Center: no GTK, so they can be tested alone."""

from __future__ import annotations

from typing import Any, Callable

from src.shared.i18n import tr



# Settings that name a place in the panel get a list of the places there are.
CONTAINER_KEYS = ("container", "position", "target_container")
CONTAINER_OPTIONS = [
    "top-panel",
    "top-panel-left",
    "top-panel-box-widgets-left",
    "top-panel-center",
    "top-panel-right",
    "top-panel-systray",
    "top-panel-after-systray",
    "bottom-panel",
    "bottom-panel-left",
    "bottom-panel-box-widgets-left",
    "bottom-panel-center",
    "bottom-panel-right",
    "bottom-panel-box-systray",
    "bottom-panel-box-for-buttons",
    "single-panel-start",
    "single-panel-center",
    "single-panel-end",
    "single-panel-systray",
    "single-panel-buttons",
    "single-panel-clock",
    "single-panel-show-desktop",
    "background",
]

HINT_SUFFIXES = ("_hint", "_section_hint", "_items_hint")

THEME_KEY = "theme"
PANEL_KEY = "org.jfshell.panel"
PLUGIN_PREFIX = "org.jfshell.plugin."
# Categories above the "Plugins" heading of the sidebar
PINNED = (THEME_KEY, PANEL_KEY)
_TITLES = {THEME_KEY: tr("Appearance"), PANEL_KEY: tr("Panel")}


def is_hint_key(key: str) -> bool:
    """Whether a config key only holds the description of another one."""
    return key.endswith(HINT_SUFFIXES)


def pretty(key: str) -> str:
    """``show_state_badges`` becomes ``Show state badges``."""
    text = key.replace("_", " ").replace("-", " ").strip()
    return tr(text[:1].upper() + text[1:])


def category_title(ui_key: str) -> str:
    """The name of a category in the sidebar and in the title bar."""
    return _TITLES.get(ui_key) or pretty(ui_key)


def setting_kind(key: str, value: Any) -> str:
    """Which control a setting gets: switch, spin, entry, list, combo or label."""
    if key.lower() in CONTAINER_KEYS:
        return "combo"
    if isinstance(value, bool):
        return "switch"
    if isinstance(value, str):
        return "entry"
    if isinstance(value, (int, float)):
        return "spin"
    if isinstance(value, list):
        return "list"
    return "label"


def bool_like(value: Any, default: Any) -> Any:
    """An 0/1 the default config declares as a boolean is shown as a switch."""
    if (
        isinstance(default, bool)
        and isinstance(value, int)
        and not isinstance(value, bool)
        and value in (0, 1)
    ):
        return bool(value)
    return value


def combo_options(value: Any) -> list[str]:
    """The places to choose from, with the current one kept even if it is unusual."""
    if isinstance(value, str) and value and value not in CONTAINER_OPTIONS:
        return [value, *CONTAINER_OPTIONS]
    return list(CONTAINER_OPTIONS)


def list_kind(value: list) -> str:
    """``list:int``, ``list:float`` or ``list:str``, by the first element."""
    if value and type(value[0]) is int:
        return "list:int"
    if value and type(value[0]) is float:
        return "list:float"
    return "list:str"


def guess_scalar(text: str) -> Any:
    """A typed value from free text: int, then float, then true/false, else text."""
    try:
        return int(text)
    except (ValueError, TypeError):
        pass
    try:
        return float(text)
    except (ValueError, TypeError):
        pass
    lowered = text.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    return text


def cast_text(text: str, kind: str | None = None) -> Any:
    """The value an entry holds. ``kind`` is what the setting was when it was loaded.

    ``str`` stays text even when it looks like a number, ``list:*`` is split on
    commas, and no kind (a field the user added) is guessed with guess_scalar.
    """
    if kind == "str":
        return text
    if kind and kind.startswith("list:"):
        element = kind.split(":", 1)[1]
        result: list[Any] = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                result.append(
                    int(part)
                    if element == "int"
                    else float(part)
                    if element == "float"
                    else part
                )
            except ValueError:
                result.append(part)
        return result
    return guess_scalar(text)


def build_search_blob(
    title: str,
    data: dict,
    hint_for: Callable[..., str],
    path: list[str],
) -> str:
    """Lower-case text a search is matched against: the names and hints of a category."""
    parts: list[str] = [title]

    def walk(section: dict, prefix: list[str]) -> None:
        for key, value in section.items():
            if is_hint_key(key):
                continue
            parts.extend([pretty(key), key])
            hint = hint_for(*prefix, key)
            if hint:
                parts.append(hint)
            if isinstance(value, dict):
                walk(value, [*prefix, key])
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict) and item.get("name"):
                        parts.append(str(item["name"]))

    walk(data, path)
    return " ".join(parts).casefold()


def matches(query: str, blob: str) -> bool:
    """Whether every word of the query is somewhere in the text."""
    return all(term in blob for term in query.casefold().split())
