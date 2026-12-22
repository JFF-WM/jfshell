"""Panel layout mode helpers.

Two layout modes exist:
  * "classic": top and bottom panels (default)
  * "single":  one exclusive bottom panel hosting every widget

The mode is read once, at startup, and every part of the shell builds itself
for it. Changing the mode therefore means storing it and starting again, see
``set_panel_mode`` and ``Panel.restart_shell``.
"""

PANEL_MODE_KEY = ["org.jfshell.panel", "mode"]
MODE_CLASSIC = "classic"
MODE_SINGLE = "single"
PANEL_MODES = (MODE_CLASSIC, MODE_SINGLE)


def normalize_panel_mode(value: object) -> str:
    """Any stored value as one of PANEL_MODES; unknown values mean classic."""
    return MODE_SINGLE if str(value).strip().lower() == MODE_SINGLE else MODE_CLASSIC


def other_panel_mode(mode: str) -> str:
    """The mode a toggle switches to."""
    return MODE_CLASSIC if normalize_panel_mode(mode) == MODE_SINGLE else MODE_SINGLE


def get_panel_mode(config_handler) -> str:
    try:
        value = config_handler.get_root_setting(PANEL_MODE_KEY, MODE_CLASSIC)
    except Exception:
        return MODE_CLASSIC
    return normalize_panel_mode(value)


def set_panel_mode(config_handler, mode: str) -> bool:
    """Stores the layout mode. Returns True when it differs from the stored one.

    Nothing is written when the mode does not change, so asking for the active
    mode never restarts anything.
    """
    target = normalize_panel_mode(mode)
    if get_panel_mode(config_handler) == target:
        return False
    return bool(config_handler.set_root_setting(list(PANEL_MODE_KEY), target))


def is_single_mode(source) -> bool:
    """Accepts a panel instance (with config_handler) or a config handler."""
    handler = getattr(source, "config_handler", source)
    return get_panel_mode(handler) == MODE_SINGLE


# Look of the single panel: "quiet" is a darker, borderless bar.
SINGLE_STYLE_KEY = ["org.jfshell.panel", "single", "style"]
STYLE_QUIET = "quiet"
STYLE_STANDARD = "standard"
SINGLE_STYLES = (STYLE_QUIET, STYLE_STANDARD)


def is_quiet_style(source) -> bool:
    """Whether the single panel is in use with its quiet look."""
    handler = getattr(source, "config_handler", source)
    if not is_single_mode(handler):
        return False
    value = handler.get_root_setting(SINGLE_STYLE_KEY, STYLE_QUIET)
    return str(value).strip().lower() != STYLE_STANDARD


# Vertical space the single panel takes around its content (px).
# Keep in sync with the vertical padding of the single panel boxes (2+2) and the border.
SINGLE_PANEL_CHROME = 5
# Top border of the single panel (px).
SINGLE_PANEL_BORDER = 1
# Margin above and below each button (px).
SINGLE_BUTTON_MARGIN = 2
# Border + padding inside a button, vertical (px).
SINGLE_BUTTON_CHROME = 8
SINGLE_DEFAULT_HEIGHT = 40
SINGLE_MIN_BUTTON_HEIGHT = 20
SINGLE_MIN_ICON = 12
# Auto icon size as a share of the button height.
SINGLE_ICON_RATIO = 0.6


def _as_int(value, fallback):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback


def single_panel_metrics(
    config_handler,
    icon_override: int = 0,
    panel: str = "single",
    default_height: int = SINGLE_DEFAULT_HEIGHT,
) -> dict:
    """Sizes shared by every widget of the single panel, derived from its height.

    ``default_height`` is used when the panel has no height, or an unusable one.
    """
    height = max(
        _as_int(
            config_handler.get_root_setting(
                ["org.jfshell.panel", panel, "height"], default_height
            ),
            default_height,
        ),
        1,
    )
    button_height = max(
        height - SINGLE_PANEL_CHROME - 2 * SINGLE_BUTTON_MARGIN,
        SINGLE_MIN_BUTTON_HEIGHT,
    )
    # Auto size is a fraction of the button, so icons keep breathing room.
    ceiling = max(button_height - SINGLE_BUTTON_CHROME, SINGLE_MIN_ICON)
    icon = max(round(button_height * SINGLE_ICON_RATIO), SINGLE_MIN_ICON)
    if icon_override > 0:
        icon = icon_override
    icon = max(min(icon, ceiling), SINGLE_MIN_ICON)
    return {
        "panel_height": height,
        "button_height": button_height,
        "icon_size": icon,
        "button_margin": SINGLE_BUTTON_MARGIN,
    }


# The tray and the quick buttons stay smaller than the dock's app icons.
SINGLE_TRAY_MIN_ICON = 16
SINGLE_TRAY_MAX_ICON = 22
SINGLE_TRAY_PADDING = 10
# Horizontal padding of an icon-only tray button, narrower than it is tall (px).
SINGLE_TRAY_WIDTH_PADDING = 6
# The same in the quiet look, where the buttons touch and this is all their spacing.
QUIET_TRAY_WIDTH_PADDING = 12
# Tray icon in the quiet look, as a share of the panel height.
QUIET_TRAY_RATIO = 0.42


def single_tray_metrics(metrics: dict, quiet: bool = False) -> dict:
    """Icon and button sizes for the tray, the buttons and the clock side.

    The dock follows the panel height, but status icons would look huge on a tall
    panel, so they are capped; their buttons stay centered in the panel. The quiet
    look draws them a little larger, closer to the weight of the app icons.
    """
    wanted = (
        metrics["panel_height"] * QUIET_TRAY_RATIO if quiet else metrics["icon_size"] * 0.6
    )
    icon = min(
        max(round(wanted), SINGLE_TRAY_MIN_ICON),
        SINGLE_TRAY_MAX_ICON,
        metrics["icon_size"],
    )
    height = min(icon + SINGLE_TRAY_PADDING, metrics["button_height"])
    if quiet:
        width = icon + QUIET_TRAY_WIDTH_PADDING
    else:
        width = min(icon + SINGLE_TRAY_WIDTH_PADDING, height)
    return {
        **metrics,
        "icon_size": icon,
        "button_height": height,
        "button_width": width,
    }


def single_edge_strip_height(config_handler) -> int:
    """Height of the strip at the panel's right edge: the whole panel below its border."""
    metrics = single_panel_metrics(config_handler)
    return max(metrics["panel_height"] - SINGLE_PANEL_BORDER, 1)


# Room between a popover and the single panel below it, and the sides of the screen.
POPOVER_GAP = 8


def popover_placement(
    anchor: tuple, popover_width: int, panel_width: int
) -> tuple[str, int, int]:
    """Where a popover of the single panel goes: ``(alignment, x, y)`` offsets.

    ``anchor`` is what it opens from, as ``(x, y, width)`` in the panel. The popover
    sits above the panel, whatever the place of the anchor in it, and is centered
    on the anchor ("center") unless it would touch a side of the screen ("start"
    or "end").
    """
    x, y, width = anchor
    left = x + width / 2 - popover_width / 2
    up = -round(y + POPOVER_GAP)
    if left + popover_width > panel_width - POPOVER_GAP:
        return "end", round(panel_width - POPOVER_GAP - x - width), up
    if left < POPOVER_GAP:
        return "start", round(POPOVER_GAP - x), up
    return "center", 0, up


# Border of a dock button, both sides together (px).
DOCK_BUTTON_BORDER = 2
DOCK_MIN_ICON = 16


# What the quiet look needs around a dock icon besides the padding of its button: the
# mark of a running app, the border of the button, that of the panel, and 1px of air.
DOCK_QUIET_CHROME = 7


def single_dock_icon_size(config_handler, padding: int) -> int:
    """Icon size at which a dock button is exactly as tall as the single panel's buttons.

    The button is the icon plus its padding and border on both sides, so the dock
    fills the height the panel gives its buttons and does not stretch the panel. The
    quiet look has no boxes to keep apart, so there the icon gets nearly all of it.
    """
    metrics = single_panel_metrics(config_handler)
    height = metrics["button_height"]
    if is_quiet_style(config_handler):
        height = metrics["panel_height"] - DOCK_QUIET_CHROME
        return max(height - 2 * max(padding, 0), DOCK_MIN_ICON)
    return max(height - 2 * max(padding, 0) - DOCK_BUTTON_BORDER, DOCK_MIN_ICON)


# Stock icon size of panel buttons (px), the -gtk-icon-size of the base CSS.
BOTTOM_STOCK_ICON = 22


def bottom_bar_metrics(config_handler, icon_override: int = 0) -> dict:
    """Button height and icon size for widgets hosted in a bottom bar."""
    if is_single_mode(config_handler):
        return single_panel_metrics(config_handler, icon_override)
    metrics = single_panel_metrics(config_handler, icon_override, "bottom")
    # Never smaller than the stock size, so small classic panels look as before
    metrics["icon_size"] = max(metrics["icon_size"], BOTTOM_STOCK_ICON)
    return metrics
