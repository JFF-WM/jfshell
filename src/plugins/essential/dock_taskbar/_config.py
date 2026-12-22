"""Settings of the dock taskbar."""

from src.core.panel_mode import is_quiet_style, is_single_mode, single_dock_icon_size


def _as_int(value, default, minimum=0):
    """An int setting, tolerating strings and junk from a hand-edited config."""
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


class DockTaskbarConfig:
    """Registers every setting (with hints for the Control Center) and keeps the values."""

    POSITIONS = ("bottom", "top")

    def __init__(self, plugin_instance):
        """Initializes the config handler.

        Args:
            plugin_instance: The DockTaskbarPlugin instance.
        """
        self.plugin = plugin_instance

    def register_settings(self):
        """Reads all settings, adding the missing ones with their hint."""
        self.panel_position = str(
            self.plugin.setting(["panel", "position"])
        ).lower()
        if self.panel_position not in self.POSITIONS:
            self.panel_position = "bottom"
        self.layer_always_exclusive = bool(
            self.plugin.setting(["panel", "layer_always_exclusive"])
        )
        self.all_monitors = bool(
            self.plugin.setting(["panel", "all_monitors"])
        )
        self.icon_size = _as_int(
            self.plugin.setting(["layout", "icon_size"]), 40, 8
        )
        self.spacing = _as_int(
            self.plugin.setting(["layout", "spacing"]), 6
        )
        self.button_padding = _as_int(
            self.plugin.setting(["layout", "button_padding"]),
            2,
        )
        single = is_single_mode(self.plugin.config_handler)
        self.fit_panel_height = bool(
            self.plugin.setting(["layout", "fit_panel_height"])
        )
        if single and self.fit_panel_height:
            self.icon_size = single_dock_icon_size(
                self.plugin.config_handler, self.button_padding
            )
        style = (
            str(
                self.plugin.setting(["layout", "indicator_style"])
            )
            .strip()
            .lower()
        )
        if style not in ("badge", "dots"):
            style = "badge" if single else "dots"
        self.indicator_style = style
        self.quiet = is_quiet_style(self.plugin.config_handler)
        self.show_indicators = bool(
            self.plugin.setting(["layout", "show_indicators"])
        )
        self.show_audio_indicator = bool(
            self.plugin.setting(["layout", "show_audio_indicator"])
        )
        self.show_state_badges = bool(
            self.plugin.setting(["layout", "show_state_badges"])
        )
        self.group_containers = bool(
            self.plugin.setting(["layout", "group_containers"])
        )
        self.blur_to_dock = bool(
            self.plugin.setting(["layout", "blur_to_dock"])
        )
        self.max_indicators = _as_int(
            self.plugin.setting(["layout", "max_indicators"]),
            4,
            1,
        )
        self.show_unpinned = bool(
            self.plugin.setting(["layout", "show_running_apps"])
        )
        self.cycle_on_click = bool(
            self.plugin.setting(["behavior", "cycle_on_click"])
        )
        self.hide_on_overview_drag = bool(
            self.plugin.setting(["behavior", "hide_on_overview_drag"])
        )
        self.preview_enabled = bool(
            self.plugin.setting(["preview", "enabled"])
        )
        self.preview_delay = _as_int(
            self.plugin.setting(["preview", "delay_ms"]),
            300,
        )
        self.preview_fps = _as_int(
            self.plugin.setting(["preview", "fps"]),
            24,
        )
        self.preview_width = _as_int(
            self.plugin.setting(["preview", "max_width"]),
            320,
            32,
        )
        self.preview_height = _as_int(
            self.plugin.setting(["preview", "max_height"]),
            200,
            32,
        )
        self.preview_max_windows = _as_int(
            self.plugin.setting(["preview", "max_windows"]),
            6,
            1,
        )
