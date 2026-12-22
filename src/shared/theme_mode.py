"""Which themes are light, which are dark, and which one each mode uses."""

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping

DARK, LIGHT = "dark", "light"
FALLBACK = {DARK: "adwaita", LIGHT: "adwaita-light"}
TEXT = "--main-text"

_VARIABLE = re.compile(r"(--[\w-]+)\s*:\s*([^;}]+)")
_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_REFERENCE = re.compile(r"var\(\s*(--[\w-]+)")
_HEX = re.compile(r"#([0-9a-fA-F]{3,8})\b")
_RGB = re.compile(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)")


def find_themes(folders: Iterable[Path]) -> Dict[str, Path]:
    """``{name: file}`` of every theme. An earlier folder wins over a later one."""
    themes: Dict[str, Path] = {}
    for folder in folders:
        for path in sorted(Path(folder).glob("*.css")):
            themes.setdefault(path.stem, path)
    return dict(sorted(themes.items()))


def mode_of(css: str) -> str:
    """A theme with dark text is a light one. Without a text colour it is dark."""
    names = dict(_VARIABLE.findall(_COMMENT.sub("", css)))
    value = names.get(TEXT, "")
    for _ in range(10):
        reference = _REFERENCE.search(value)
        if reference is None:
            break
        value = names.get(reference[1], "")
    if found := _RGB.search(value):
        rgb = [int(part) / 255 for part in found.groups()]
    elif found := _HEX.search(value):
        digits = found[1]
        if len(digits) < 6:
            digits = "".join(digit * 2 for digit in digits)
        rgb = [int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    else:
        return DARK
    light = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    return LIGHT if light < 0.5 else DARK


def modes_of(themes: Mapping[str, Path]) -> Dict[str, str]:
    """``{name: DARK or LIGHT}``."""
    modes = {}
    for name, path in themes.items():
        try:
            modes[name] = mode_of(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    return modes


def theme_for(mode: str, settings: Any, modes: Mapping[str, str]) -> str:
    """The theme of a mode: the one the user chose for it, the one in use when it
    is of that mode, or the one that comes with jfshell.

    Args:
        settings: The ``theme`` settings: ``default`` is the theme in use, and
            ``dark`` and ``light`` are what the user chose for each mode.
    """
    settings = settings if isinstance(settings, dict) else {}
    choices: List[Any] = [settings.get(mode), settings.get("default"), FALLBACK[mode]]
    choices += [name for name, its_mode in modes.items() if its_mode == mode]
    for name in choices:
        if isinstance(name, str) and modes.get(name) == mode:
            return name
    return ""
