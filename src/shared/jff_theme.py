"""The colours of jff's ``theme`` block, as the CSS variables of a JFShell theme."""

import re
from typing import Any, Dict, NamedTuple, Optional

from .theme_mode import DARK, LIGHT

NAMES = (
    "base",
    "surface",
    "raised",
    "border",
    "text",
    "text-dim",
    "accent",
    "on-accent",
    "success",
    "warning",
    "error",
)
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


class JffTheme(NamedTuple):
    mode: str  # what jff itself draws with
    palettes: Dict[str, Dict[str, str]]


def read_theme(reply: Any) -> Optional[JffTheme]:
    """The ``theme`` of jff's reply, None unless both palettes are complete."""
    if not isinstance(reply, dict):
        return None
    palettes = {}
    for mode in (DARK, LIGHT):
        colors = reply.get(mode)
        if not isinstance(colors, dict):
            return None
        palettes[mode] = {name: str(colors.get(name)) for name in NAMES}
        if not all(_HEX.fullmatch(color) for color in palettes[mode].values()):
            return None
    return JffTheme(LIGHT if reply.get("mode") == LIGHT else DARK, palettes)


def mix(under: str, over: str, share: float) -> str:
    """``share`` of the colour ``over`` on ``under``."""
    pairs = ((int(under[i : i + 2], 16), int(over[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(a + (b - a) * share):02x}" for a, b in pairs)


def see_through(color: str, alpha: float) -> str:
    return f"{color}{round(alpha * 255):02x}"


def css_of(theme: JffTheme, mode: str) -> str:
    """A ``:root`` block to put after a theme, whose sizes and shadows stay."""
    c = theme.palettes[mode]
    hover = mix(c["raised"], c["text"], 0.1)
    deep = mix(c["base"], "#000000", 0.55 if mode == DARK else 0.08)
    link = mix(c["accent"], c["text"], 0.25)
    groups = (
        (
            c["base"],
            (
                "color-bg-base color-bg-window color-bg-panel primary-bg"
                " theme-bg-view-primary color-bg-tab-active window-control-border-color"
            ),
        ),
        (
            c["surface"],
            (
                "color-bg-surface color-bg-popover color-bg-popover-content"
                " color-bg-menu-popup color-bg-box-primary color-bg-entry-base"
                " color-bg-entry-focus color-bg-textview color-bg-searchbar"
                " color-bg-list-header color-bg-tab-bar color-bg-tab-inactive"
                " color-bg-treeview-header color-bg-check-radio-box color-bg-status-bar"
                " theme-bg-view-secondary secondary-bg"
            ),
        ),
        (
            c["raised"],
            (
                "color-bg-raised color-bg-box-secondary color-bg-button"
                " color-bg-button-normal color-bg-button-active"
                " color-bg-button-normal-active color-bg-button-flat-active"
                " color-bg-tab-hover color-bg-tooltip theme-bg-view-tertiary"
                " theme-bg-control-base theme-status-highlight-virtual tertiary-bg"
            ),
        ),
        (hover, "color-bg-button-hover color-bg-button-normal-hover"),
        (
            mix(c["base"], c["text"], 0.03),
            (
                "color-bg-alt-row theme-bg-alternating-row color-bg-entry-disabled"
            ),
        ),
        (deep, "color-bg-deep theme-bg-under-page"),
        (deep if mode == DARK else c["surface"], "panel-shade"),
        (
            see_through(c["text"], 0.1),
            (
                "color-bg-transparent-active color-bg-button-flat-hover"
                " color-bg-menu-item-hover window-control-hover-bg"
                " theme-bg-selected-secondary"
            ),
        ),
        (
            c["text"],
            (
                "color-fg-primary theme-fg-label-primary theme-fg-control-text main-text"
            ),
        ),
        (
            mix(c["text-dim"], c["text"], 0.4),
            (
                "color-fg-secondary theme-fg-label-secondary theme-fg-header-text soft-text"
            ),
        ),
        (
            c["text-dim"],
            (
                "color-fg-muted theme-fg-label-tertiary theme-fg-placeholder"
                " theme-fg-control-text-disabled calendar-other-month color-bg-toggle-off"
            ),
        ),
        (mix(c["text-dim"], c["base"], 0.3), "color-fg-subtle theme-fg-label-quaternary"),
        (c["base"], "color-fg-inverse theme-fg-label-inverse"),
        (
            c["accent"],
            (
                "color-accent-blue color-accent-blue-dark theme-status-accent accent-blue"
                " theme-bg-selected-primary color-bg-toggle-on color-focus-ring"
                " color-bg-button-suggested color-bg-button-suggested-hover"
                " color-border-entry-focus accent-blue-light accent-bg-color accent-color"
            ),
        ),
        (
            c["on-accent"],
            (
                "theme-fg-on-accent theme-fg-text-selected"
                " theme-fg-text-alternate-selected accent-fg-color"
            ),
        ),
        (link, "color-accent-blue-link theme-fg-link"),
        (see_through(c["accent"], 0.5), "theme-bg-text-selection"),
        (
            see_through(c["accent"], 0.15),
            (
                "color-shadow-medium color-shadow-lighter shadow-medium"
                " color-shadow-hue-bleed"
            ),
        ),
        (
            c["border"],
            (
                "color-separator-line theme-decoration-separator color-border-entry-base"
                " theme-decoration-border-control theme-decoration-grid-line header-border"
                " color-accent-gray theme-status-accent-inactive theme-bg-selected-inactive"
            ),
        ),
        (c["success"], "color-status-success theme-status-success success-green"),
        (see_through(c["success"], 0.2), "color-status-success-bg success-green-light"),
        (c["warning"], "color-status-warning theme-status-warning"),
        (see_through(c["warning"], 0.2), "color-status-warning-bg"),
        (
            c["error"],
            (
                "color-status-danger theme-status-danger theme-status-error danger-red"
            ),
        ),
        (see_through(c["error"], 0.2), "color-status-danger-bg"),
    )
    lines = [
        f"  --{name}: {color};" for color, names in groups for name in names.split()
    ]
    return "/* the colours of jff's theme */\n:root {\n" + "\n".join(lines) + "\n}\n"
