import os
import sys
import warnings
import lazy_loader as lazy
from typing import Any
import gc
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # pyright: ignore
from src.core.panel_mode import (
    MODE_CLASSIC,
    PANEL_MODE_KEY,
    SINGLE_DEFAULT_HEIGHT,
    STYLE_QUIET,
    is_quiet_style,
    is_single_mode,
)
from src.shared import icon_theme
from src.shared.config_handler import ConfigHandler

# lazy_loader warns about every dotted name because it imports the parent packages
# eagerly. The leaf modules stay lazy, so the warning is only noise. This filter
# works on every lazy_loader version (load(suppress_warning=...) does not exist
# in older ones).
warnings.filterwarnings(
    "ignore",
    message="subpackages can technically be lazily loaded",
    category=RuntimeWarning,
)

IPC_MODULE = lazy.load("src.core.compositor.ipc")
CREATE_PANEL_MODULE = lazy.load("src.core.create_panel")
GTK_HELPERS_MODULE = lazy.load("src.shared.gtk_helpers")
PLUGIN_LOADER_MODULE = lazy.load("src.core.plugin_loader.loader")
DATA_HELPERS_MODULE = lazy.load("src.shared.data_helpers")
PATH_HELPERS_MODULE = lazy.load("src.shared.path_handler")
GLOBAL_LOOP_MODULE = lazy.load("src.plugins.core._event_loop")

# Panel windows stay transparent while plugins, CSS and layout are still
# settling, so the bar appears once, fully built, instead of visibly growing.
REVEAL_POLL_MS = 16  # how often the startup state is checked (about one frame)
REVEAL_QUIET_TICKS = 3  # consecutive unchanged checks needed before revealing
REVEAL_MAX_WAIT_MS = 8000  # never keep the panel hidden longer than this
REVEAL_FADE_MS = 120  # fade-in length; hides any last layout nudge
# Start the "defer_start" plugins before the reveal instead of after it. Their
# stylesheets are only imported once they run, and the reload that follows restyled
# the panel (icon sizes, spacing) while it was already visible. Set to False to get
# the faster first paint back at the cost of that restyle.
REVEAL_WAIT_DEFERRED = True


class Panel(Adw.Application):
    def __init__(self, logger, ipc_server, application_id=None):
        super().__init__(application_id=application_id)
        """
        Initializes the application and sets up required configurations and components.
        Args:
            application_id (str): The application ID.
        """
        self.logger = logger
        self.panel_instance = None
        self.style_css_config = None
        # Set by restart_shell(); main.py turns it into the exit code that makes
        # the launcher start a new process.
        self.restart_requested = False
        self.connect("activate", self.on_activate)
        self.config_handler = ConfigHandler(self)
        self.config_path = self.config_handler._setup_config_paths()
        self.config_data = self.config_handler.load_config()
        self.path_handler = PATH_HELPERS_MODULE.PathHandler(self)  # pyright: ignore
        self.ipc = IPC_MODULE.IPC()  # pyright: ignore
        self.data_helper = DATA_HELPERS_MODULE.DataHelpers()  # pyright: ignore
        self.ipc_server = ipc_server
        self.display = None
        self.args = sys.argv
        self.gtk_helpers = GTK_HELPERS_MODULE.GtkHelpers(self)  # pyright: ignore
        self.update_widget = self.gtk_helpers.update_widget
        self._set_monitor_dimensions()
        self.config_handler._start_watcher()
        self.plugins = None
        self.plugin_loader = None
        self.plugin_metadata = None
        GLib.idle_add(self.start_plugin_loader)
        self._gc_started = False
        self._hidden_windows: list[Gtk.Window] = []
        self._reveal_timeout_id = 0
        self._reveal_started_at = 0
        self._reveal_quiet_ticks = 0
        self._reveal_last_layout: tuple[int, ...] = ()
        self._fade_animations: list = []
        self._sync_icon_theme()

    def _sync_icon_theme(self):
        """Tabler icons for the interface, over the org.gnome.desktop.interface
        icon-theme (which still gives the application icons); follows changes."""
        gtk_settings = Gtk.Settings.get_default()
        display = Gdk.Display.get_default()
        if gtk_settings is None or display is None:
            return
        root = os.path.join(self.config_handler.cache_folder, "icons")
        search = Gtk.IconTheme.get_for_display(display)
        search.add_search_path(root)
        search.add_search_path(str(icon_theme.DIRECTORY))
        system = gtk_settings.props.gtk_icon_theme_name
        gsettings = None
        source = Gio.SettingsSchemaSource.get_default()
        if source and source.lookup("org.gnome.desktop.interface", True):
            gsettings = Gio.Settings.new("org.gnome.desktop.interface")

        def apply(*_args):
            parent = (gsettings and gsettings.get_string("icon-theme")) or system
            try:
                name = icon_theme.write_theme(root, parent)
            except OSError as e:
                self.logger.error(f"Cannot write the Tabler icon theme: {e}")
                name = parent
            gtk_settings.props.gtk_icon_theme_name = name
            self.logger.info(f"Icon theme: {name} (applications from {parent})")

        apply()
        if gsettings:
            gsettings.connect("changed::icon-theme", apply)
            self._icon_gsettings = gsettings  # keep alive

    def run_gc_cleanup(self):
        """Called ONCE during core startup, NOT by plugins."""
        if self._gc_started:
            return
        self._gc_started = True

        # Single 5-minute delay
        GLib.timeout_add_seconds(300, self._initial_delayed_sweep)

    def _initial_delayed_sweep(self):
        gc.collect()
        self.logger.info("Maintenance: Post-boot memory sweep complete.")
        # Single 3-hour timer
        GLib.timeout_add_seconds(10800, self._periodic_gc)
        return False

    def _periodic_gc(self):
        gc.collect()
        self.logger.debug("Maintenance: 3-hour periodic memory cleanup executed.")
        return True

    def start_plugin_loader(self):
        self.plugin_loader = PLUGIN_LOADER_MODULE.PluginLoader(self)  # pyright: ignore
        self.plugins = self.plugin_loader.plugins
        self.plugin_metadata = self.plugin_loader.plugin_metadata_map
        return False

    def _hide_until_ready(self, window: Gtk.Window) -> None:
        """
        Keeps a freshly created panel window fully transparent until startup is
        done. The window is still mapped (exclusive zone and layout work as
        usual); only its drawing is suppressed, so nothing visibly moves while
        plugins add their widgets and the stylesheet is regenerated and reloaded.
        """
        window.set_opacity(0.0)
        self._hidden_windows.append(window)
        if self._reveal_timeout_id == 0:
            self._reveal_started_at = GLib.get_monotonic_time()
            self._reveal_quiet_ticks = 0
            self._reveal_timeout_id = GLib.timeout_add(
                REVEAL_POLL_MS, self._reveal_tick
            )

    def _css_is_settled(self) -> bool:
        """
        True when no stylesheet write is queued and the stylesheet in use is the
        one on disk. A file that was just written is loaded here, right away,
        rather than after the file monitor and its timer: otherwise the panel
        could be revealed first and restyled while visible.
        """
        try:
            generator = self.plugin_loader.plugins["css_generator"]
        except Exception:
            generator = None
        has_pending = getattr(generator, "has_pending_write", None)
        if callable(has_pending) and has_pending():
            return False
        return self.gtk_helpers.sync_css_now()

    def _fit_top_panel(self) -> None:
        """
        Fits the top panel's widgets now. The top_panel plugin only fits on its
        own timer, which could fire after the reveal and visibly resize and
        re-pad the icons of every plugin that added one in the meantime.
        """
        try:
            self.plugin_loader.plugins["top_panel"].fit_now()
        except Exception:
            pass

    def _layout_signature(self) -> tuple[int, ...]:
        """Widths of the top panel sections; they change while plugins load."""
        names = (
            "top_panel_box_left",
            "top_panel_box_center",
            "top_panel_grid_right",
        )
        widths = []
        for name in names:
            widget = getattr(self, name, None)
            widths.append(widget.get_width() if widget is not None else 0)
        return tuple(widths)

    def _reveal_tick(self) -> bool:
        """
        Timer callback: reveals the panels once plugins finished loading, the CSS
        is settled and the layout stopped changing for REVEAL_QUIET_TICKS checks
        in a row, or when REVEAL_MAX_WAIT_MS has passed.
        """
        elapsed_ms = (GLib.get_monotonic_time() - self._reveal_started_at) / 1000
        if elapsed_ms < REVEAL_MAX_WAIT_MS:
            loader = getattr(self, "plugin_loader", None)
            started = getattr(self, "plugins_startup_finished", False)
            wait_deferred = REVEAL_WAIT_DEFERRED and loader is not None
            if started and wait_deferred:
                loader.start_deferred_plugins()  # runs once, later calls do nothing
            if started:
                self._fit_top_panel()
            layout = self._layout_signature()
            quiet = (
                started
                and not (wait_deferred and loader.deferred_plugins_pending())
                and self._css_is_settled()
                and layout == self._reveal_last_layout
            )
            self._reveal_last_layout = layout
            self._reveal_quiet_ticks = self._reveal_quiet_ticks + 1 if quiet else 0
            if self._reveal_quiet_ticks < REVEAL_QUIET_TICKS:
                return True
        self._reveal_windows()
        return False

    def _reveal_windows(self) -> None:
        """Makes every panel window held back by _hide_until_ready visible."""
        self._reveal_timeout_id = 0
        for window in self._hidden_windows:
            self._fade_in(window)
        self._hidden_windows.clear()
        self.logger.info("Panels revealed after startup settled.")
        # Normally a no-op: _reveal_tick already started the "defer_start" plugins
        # (unless REVEAL_WAIT_DEFERRED is off, then they start now).
        loader = getattr(self, "plugin_loader", None)
        if loader is not None:
            loader.start_deferred_plugins()

    def _fade_in(self, window: Gtk.Window) -> None:
        """Fades a panel window in instead of cutting to full opacity."""
        try:
            target = Adw.PropertyAnimationTarget.new(window, "opacity")
            animation = Adw.TimedAnimation.new(window, 0.0, 1.0, REVEAL_FADE_MS, target)
            # Keep a reference while it plays; drop it (and force 1.0) when done.
            self._fade_animations.append(animation)

            def _done(anim, window=window):
                window.set_opacity(1.0)
                if anim in self._fade_animations:
                    self._fade_animations.remove(anim)

            animation.connect("done", _done)
            animation.play()
        except Exception:
            window.set_opacity(1.0)

    def get_config(self, key_path: list[str] | str, default: Any = None) -> Any:
        """Safely retrieves a configuration value using a list of keys."""
        if isinstance(key_path, str):
            key_path = key_path.split(".")

        data = self.config_data
        for key in key_path:
            if isinstance(data, dict):
                data = data.get(key)
            else:
                return default
            if data is None:
                return default
        return data

    def get_setting_add_hint(
        self, key_path: list[str] | str, default_value: Any, hint: str | tuple[str, ...]
    ) -> Any:
        """
        Registers a configuration hint for the Control Center and returns the value.
        """
        plugin_id = "org.jfshell.panel"
        self.config_handler.set_setting_hint(plugin_id, key_path, hint)
        return self.get_config(key_path, default_value)

    def set_panel_instance(self, panel_instance):
        self.panel_instance = panel_instance

    def _set_monitor_dimensions(self):
        self.logger.debug("Setting monitor dimensions...")
        try:
            from gi.repository import Gdk

            display = Gdk.Display.get_default()
            monitors = display.get_monitors() if display else []
            monitor = None
            primary_name = self.get_config(
                ["org.jfshell.panel", "primary_output", "name"]
            )
            for m in monitors:
                if primary_name and m.get_connector() == primary_name:
                    monitor = m
                    break
            if monitor is None and monitors:
                monitor = monitors[0]
            if monitor:
                geom = monitor.get_geometry()
                self.monitor_width, self.monitor_height = geom.width, geom.height
                self.monitor_name = monitor.get_connector() or "unknown"
            else:
                self.monitor_width, self.monitor_height = 1920, 1080
                self.monitor_name = "fallback"
            self.logger.info(
                f"Monitor dimensions set for {self.monitor_name}: "
                f"{self.monitor_width}x{self.monitor_height}"
            )
        except Exception as e:
            self.logger.error(f"Could not query Gdk monitors: {e}")
            self.monitor_width, self.monitor_height = 1920, 1080
            self.monitor_name = "fallback"

    def on_activate(self, *__):
        """
        Initializes the shell and sets up all required components.
        Args:
            app: The application instance.
        """
        self.logger.info("Activating application...")
        GLib.idle_add(self._load_plugins)
        self.logger.info("Application activation completed.")

    def _load_plugins(self):
        """
        Load plugins asynchronously.
        """
        if self.plugin_loader:
            self.logger.debug("Loading plugins...")
            self.plugin_loader.load_plugins()  # pyright: ignore
            self.logger.info("Plugins loading finished.")
            return False
        self.logger.warning("Panel: re-trying load plugins...")
        return True

    def do_activate(self):
        self.setup_panels()
        GLib.idle_add(self.load_css)

    def load_css(self):
        self.gtk_helpers.load_css_from_file()

        # Monitor ONLY the master generated styles.css
        styles_css_path = self.path_handler.get_config_dir() / "jfshell-styles.css"
        self.css_monitors = []

        gio_file_css = Gio.File.new_for_path(str(styles_css_path))
        # Gio.FileMonitorFlags.NONE is fine, GTK will reload when the generator finishes writing
        monitor_css = gio_file_css.monitor_file(Gio.FileMonitorFlags.NONE, None)
        monitor_css.connect("changed", self.gtk_helpers.on_css_file_changed)
        self.css_monitors.append(monitor_css)

        self.logger.info("Panel CSS watcher attached to master styles.css")
        return False

    def setup_panels(self):
        """
        Set up all panels (top, bottom) based on the configuration.
        Each panel's properties are determined by the KDL configuration file.
        """
        self.logger.info("Setting up panels...")
        panel_kdl = self.config_data.get("org.jfshell.panel", {})
        self.get_setting_add_hint(
            list(PANEL_MODE_KEY),
            MODE_CLASSIC,
            "Panel layout: 'classic' (top and bottom panels) or 'single' (one "
            "exclusive bottom panel). Takes effect on restart; the panel_mode IPC "
            "command stores the mode and restarts.",
        )
        if is_single_mode(self):
            single_config = panel_kdl.get("single")
            try:
                self._setup_single_panel(
                    single_config if isinstance(single_config, dict) else {}
                )
            except Exception as e:
                self.logger.error(f"Failed to set up single panel: {e}", exc_info=True)
            self.logger.info("Panels setup completed.")
            return
        for panel_type, config in panel_kdl.items():
            try:
                if panel_type == "top":
                    self._setup_top_panel(config)
                elif panel_type == "bottom":
                    self._setup_bottom_panel(config)
                else:
                    pass
            except Exception as e:
                self.logger.error(
                    f"Failed to set up {panel_type} panel: {e}", exc_info=True
                )
        self.logger.info("Panels setup completed.")

    def _setup_single_panel(self, config):
        """
        Create the one exclusive bottom panel used by the single layout mode.

        The window also answers to ``top_panel`` and ``bottom_panel``, so plugins
        that look those up keep working without knowing which mode is active.
        """
        self.logger.debug("Setting up single panel...")
        # Always exclusive: windows are laid out above it, never under it. There is
        # no setting for this, a single panel that reserves nothing is a bug.
        exclusive = True
        layer_position = self.get_setting_add_hint(
            ["org.jfshell.panel", "single", "layer_position"],
            config.get("layer_position", "TOP"),
            "Layer position (panels are always placed on TOP)",
        )
        height = self.get_setting_add_hint(
            ["org.jfshell.panel", "single", "height"],
            float(SINGLE_DEFAULT_HEIGHT),
            "Height of the single panel",
        )
        margin_bottom = self.get_setting_add_hint(
            ["org.jfshell.panel", "single", "margin_bottom"],
            0,
            "Margin bottom of the single panel",
        )

        self.single_panel = CREATE_PANEL_MODULE.CreatePanel(
            self.panel_instance,  # pyright: ignore
            "BOTTOM",
            layer_position,
            exclusive,
            int(self.monitor_width),  # pyright: ignore
            int(height),  # pyright: ignore
            "single-panel",
            "JFShell-Single",
            margin_bottom=margin_bottom,  # pyright: ignore
        )
        if is_quiet_style(self):
            self.single_panel.add_css_class(STYLE_QUIET)
        self.top_panel = self.single_panel
        self.bottom_panel = self.single_panel
        if config.get("enabled", True):
            self._hide_until_ready(self.single_panel)
            self.single_panel.present()
        self.logger.info("Single panel setup completed.")

    def restart_shell(self) -> None:
        """
        Quit so that the launcher starts a fresh process.

        The layout mode is read while the shell is built, so a new mode is applied
        by starting again. main.py exits with a restart code when this was asked.
        """
        self.logger.info("Restart requested.")
        self.restart_requested = True
        self.quit()

    def _setup_top_panel(self, config):
        """
        Configure the top panel based on the provided configuration.
        """
        self.logger.debug("Setting up top panel...")
        anchor_edge = "TOP"
        css_class = "top-panel"

        exclusive = self.get_setting_add_hint(
            ["org.jfshell.panel", "top", "Exclusive"],
            bool(config.get("Exclusive", 1.0)),
            "Reserve space for the top panel",
        )
        layer_position = self.get_setting_add_hint(
            ["org.jfshell.panel", "top", "layer_position"],
            config.get("layer_position", "TOP"),
            "Layer position (panels are always placed on TOP)",
        )
        width = self.get_setting_add_hint(
            ["org.jfshell.panel", "top", "width"],
            self.monitor_width,
            "Width of the top panel",
        )
        height = self.get_setting_add_hint(
            ["org.jfshell.panel", "top", "height"], 32.0, "Height of the top panel"
        )
        margin_top = self.get_setting_add_hint(
            ["org.jfshell.panel", "top", "margin_top"],
            0,
            "Margin top of the top panel",
        )
        margin_bottom = self.get_setting_add_hint(
            ["org.jfshell.panel", "top", "margin_bottom"],
            0,
            "Margin bottom of the top panel",
        )

        namespace = "JFShell-Top"

        self.top_panel = CREATE_PANEL_MODULE.CreatePanel(
            self.panel_instance,  # pyright: ignore
            anchor_edge,
            layer_position,
            exclusive,
            width,  # pyright: ignore
            height,  # pyright: ignore
            css_class,
            namespace,
            margin_top=margin_top,  # pyright: ignore
            margin_bottom=margin_bottom,  # pyright: ignore
        )
        if config.get("enabled", True):
            self._hide_until_ready(self.top_panel)
            self.top_panel.present()
        self.logger.info("Top panel setup completed.")

    def _setup_bottom_panel(self, config):
        """
        Configure the bottom panel based on the provided configuration.
        """
        self.logger.debug("Setting up bottom panel...")
        anchor_edge = "BOTTOM"
        css_class = "bottom-panel"

        exclusive = self.get_setting_add_hint(
            ["org.jfshell.panel", "bottom", "Exclusive"],
            bool(config.get("Exclusive", 1.0)),
            "Reserve space for the bottom panel",
        )
        layer_position = self.get_setting_add_hint(
            ["org.jfshell.panel", "bottom", "layer_position"],
            config.get("layer_position", "TOP"),
            "Layer position (panels are always placed on TOP)",
        )
        width = self.get_setting_add_hint(
            ["org.jfshell.panel", "bottom", "width"],
            -1,  # -1: the window is as wide as the dock, not the monitor
            "Width of the bottom panel",
        )
        height = self.get_setting_add_hint(
            ["org.jfshell.panel", "bottom", "height"],
            32.0,
            "Height of the bottom panel",
        )
        namespace = "JFShell-Bottom"

        self.bottom_panel = CREATE_PANEL_MODULE.CreatePanel(
            self.panel_instance,  # pyright: ignore
            anchor_edge,
            layer_position,
            exclusive,
            width,  # pyright: ignore
            height,  # pyright: ignore
            css_class,
            namespace,
        )
        if config.get("enabled", True):
            self._hide_until_ready(self.bottom_panel)
            self.bottom_panel.present()
        self.logger.info("Bottom panel setup completed.")
