def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.css_generator",
        "name": "Css Generator",
        "version": "1.5.5",
        "enabled": True,
        "priority": 11111,
        "deps": ["event_manager"],
    }


def get_plugin_class():
    import inspect
    import re
    import sys
    import hashlib
    from pathlib import Path
    from gi.repository import Adw, Gio
    from src.plugins.core._base import BasePlugin
    from src.shared import jff_theme, theme_mode

    DEFAULT_THEME = "alpha"
    OUTPUT_CSS_FILE_NAME = "jfshell-styles.css"
    MY_ID = "org.jfshell.plugin.css_generator"
    # Identify themes by the standard resource path pattern
    THEME_INDICATOR = "resources/themes/css/"
    THEME_KEY = ["org.jfshell.panel", "theme"]
    FOLLOW_KEY = THEME_KEY + ["follow_jff"]
    # The preference that applications (and the desktop portal) read.
    INTERFACE = "org.gnome.desktop.interface"
    SCHEME = "color-scheme"
    SCHEMES = {theme_mode.DARK: "prefer-dark", theme_mode.LIGHT: "prefer-light"}

    class CSSGeneratorPlugin(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.config_dir = self.path_handler.get_config_dir()
            self.output_css_path = self.config_dir / OUTPUT_CSS_FILE_NAME
            self.custom_css_path = self.config_dir / "custom.css"
            self.manual_css_registry = {}
            self.monitors = {}
            self._debounce_id = 0
            self._last_content_hash = None
            self._mode_listeners = []
            self._desktop = None
            self._jff_theme = None
            self._import_regex = re.compile(r'@import\s+url\("([^"]+)"\);')

        def on_start(self):
            # 1. First, sync the registry to remove only non-matching themes
            self._sync_registry_on_start()

            # 2. Watch custom.css if it exists
            if self.custom_css_path.exists():
                self._register_and_monitor(self.custom_css_path)

            self._jff_theme = self._read_jff_theme()
            events = self.plugins.get("event_manager")
            if events is not None:
                events.subscribe_to_event(
                    "config-reloaded", self._on_jff_reloaded, "css_generator"
                )

            # 3. Register font settings
            self.generate_styles_css(is_startup=True)
            self.log_monitored_files()
            self._apply_mode_to_widgets()
            self._follow_desktop()

        # ------------------------------------------------- the colours of jff
        def _read_jff_theme(self):
            try:
                return jff_theme.read_theme(self.ipc.get_theme())
            except Exception as e:
                self.logger.error(f"Could not read the theme of jff: {e}")
                return None

        def has_jff_theme(self) -> bool:
            """Whether this jff gives its colours to other programs."""
            return self._jff_theme is not None

        def follows_jff(self) -> bool:
            """Whether the panel draws with them."""
            wanted = self._config_handler.get_root_setting(FOLLOW_KEY, True)
            return self.has_jff_theme() and bool(wanted)

        def follow_jff(self, on: bool) -> None:
            self._config_handler.set_root_setting(FOLLOW_KEY, on)
            self.generate_styles_css()

        def _on_jff_reloaded(self, _msg) -> None:
            def read():
                self.schedule_in_gtk_thread(self._use_jff_theme, self._read_jff_theme())

            self.run_in_thread(read)

        def _use_jff_theme(self, theme) -> None:
            before = self._jff_theme
            if theme is None or theme == before:
                return
            self._jff_theme = theme
            turned = before is not None and theme.mode != before.mode
            if turned and self.follows_jff() and theme.mode != self.mode():
                self.set_mode(theme.mode)
            self.generate_styles_css()

        # ------------------------------------------------- dark and light mode
        def themes(self) -> dict:
            """``{name: mode}`` of the themes of the user and of jfshell."""
            root = Path(self.path_handler.get_root_path())
            folders = [Path(self.path_handler.get_data_dir()), root]
            return theme_mode.modes_of(
                theme_mode.find_themes(f / "resources/themes/css" for f in folders)
            )

        def current_theme(self) -> str:
            return self._config_handler.get_root_setting(
                THEME_KEY + ["default"], DEFAULT_THEME
            )

        def mode(self) -> str:
            """``dark`` or ``light``: what the theme in use is."""
            return self.themes().get(self.current_theme(), theme_mode.DARK)

        def theme_of(self, mode: str) -> str:
            """The theme that a mode uses."""
            settings = self._config_handler.get_root_setting(THEME_KEY, {})
            return theme_mode.theme_for(mode, settings, self.themes())

        def choose_theme(self, mode: str, name: str) -> None:
            """Sets the theme of a mode; it shows now when that mode is on."""
            self._config_handler.set_root_setting(THEME_KEY + [mode], name)
            if self.mode() == mode:
                self._use_theme(name)

        def set_mode(self, mode: str, tell_desktop: bool = True) -> None:
            """Turns dark or light on, in the panel and in the applications."""
            if mode != self.mode():
                other, name = self.mode(), self.theme_of(mode)
                if not name:
                    self.logger.error(f"There is no {mode} theme.")
                    return
                # So that switching back finds the theme that was in use.
                self._config_handler.set_root_setting(
                    THEME_KEY + [other], self.current_theme()
                )
                self._use_theme(name)
            if tell_desktop and self._desktop is not None:
                if self._desktop.get_string(SCHEME) != SCHEMES[mode]:
                    self._desktop.set_string(SCHEME, SCHEMES[mode])
            for listener in list(self._mode_listeners):
                listener(mode)

        def add_mode_listener(self, listener) -> None:
            """Calls ``listener(mode)`` whenever dark or light is turned on."""
            self._mode_listeners.append(listener)

        def remove_mode_listener(self, listener) -> None:
            if listener in self._mode_listeners:
                self._mode_listeners.remove(listener)

        def _use_theme(self, name: str) -> None:
            self._config_handler.set_root_setting(THEME_KEY + ["default"], name)
            # Every theme that was loaded, or the last import would win.
            for path_str in [p for p in self.monitors if THEME_INDICATOR in p]:
                self.monitors.pop(path_str).cancel()
                self.manual_css_registry.pop(path_str, None)
            self._apply_mode_to_widgets()
            self.generate_styles_css()

        def _apply_mode_to_widgets(self) -> None:
            """The parts that libadwaita draws follow the theme too."""
            dark = self.mode() == theme_mode.DARK
            Adw.StyleManager.get_default().set_color_scheme(
                Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT
            )

        def _follow_desktop(self) -> None:
            """When another program changes the preference, the panel follows."""
            source = Gio.SettingsSchemaSource.get_default()
            schema = source.lookup(INTERFACE, True) if source else None
            if schema is None or not schema.has_key(SCHEME):
                return
            self._desktop = Gio.Settings.new(INTERFACE)
            self._desktop.connect(f"changed::{SCHEME}", self._on_desktop_changed)
            self._desktop.get_string(SCHEME)  # it only reports a key that was read

        def _on_desktop_changed(self, desktop, key) -> None:
            wanted = desktop.get_string(key)
            dark = wanted == SCHEMES[theme_mode.DARK]
            mode = theme_mode.DARK if dark else theme_mode.LIGHT
            if mode != self.mode():
                self.set_mode(mode, tell_desktop=False)

        def on_disable(self):
            for monitor in self.monitors.values():
                monitor.cancel()
            self.monitors.clear()

        def _sync_registry_on_start(self):
            """Removes themes that don't match config from registry before generation."""
            if not self.output_css_path.exists():
                return

            current_theme = self._config_handler.get_root_setting(
                ["org.jfshell.panel", "theme", "default"], DEFAULT_THEME
            )

            try:
                content = self.output_css_path.read_text(encoding="utf-8")
                # Clear existing logic-state to rebuild correctly
                self.manual_css_registry.clear()

                for match in self._import_regex.finditer(content):
                    rel_path_str = match.group(1)

                    # If the path is a theme resource
                    if THEME_INDICATOR in rel_path_str:
                        # Extract the theme name (e.g., tokyo-night from path/tokyo-night.css)
                        theme_name = rel_path_str.split("/")[-1].replace(".css", "")

                        # Only re-register if it matches current config
                        if theme_name != current_theme:
                            self.logger.info(
                                f"Filtering out anterior theme: {theme_name}"
                            )
                            continue

                    abs_path = (self.config_dir / rel_path_str).resolve()
                    if abs_path.exists():
                        # Add back to registry but don't schedule generation yet
                        self._register_and_monitor(abs_path, schedule=False)
            except Exception as e:
                self.logger.error(f"Registry Sync Error: {e}")

        def log_monitored_files(self):
            if not self.monitors:
                self.logger.info("CSS Watcher: No files active.")
                return
            self.logger.info(f"CSS Watcher: Active on {len(self.monitors)} files.")
            for path_str in sorted(self.monitors.keys()):
                self.logger.info(f"  [WATCHING] {path_str}")

        def _register_and_monitor(self, path: Path, schedule=True):
            path_str = str(path)
            if path_str in self.monitors:
                return

            self.manual_css_registry[path_str] = path
            try:
                gio_file = Gio.File.new_for_path(path_str)
                monitor = gio_file.monitor_file(
                    Gio.FileMonitorFlags.WATCH_HARD_LINKS, None
                )
                monitor.connect("changed", self._on_source_css_changed)
                self.monitors[path_str] = monitor

                if schedule:
                    self._schedule_generation()
            except Exception as e:
                self.logger.error(f"Failed to watch {path_str}: {e}")

        def _on_source_css_changed(self, monitor, file, other_file, event_type):
            valid_events = [
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.CREATED,
            ]
            if event_type in valid_events:
                self.logger.info(f"Detected change in source: {file.get_path()}")
                self._last_content_hash = None
                self._schedule_generation()

        def install_css(self, css_filename: str):
            try:
                # inspect.stack() reads the source of every frame and
                # inspect.getmodule() probes every module in sys.modules (which
                # realizes lazily loaded ones), so read the caller's file directly.
                caller_file = sys._getframe(1).f_globals.get("__file__")
                if not caller_file:
                    return
                caller_dir = Path(caller_file).parent
                css_path = (caller_dir / css_filename).resolve()
                if css_path.exists():
                    self._register_and_monitor(css_path)
            except Exception as e:
                self.logger.error(f"install_css failed: {e}")

        def _schedule_generation(self):
            if self._debounce_id:
                self.glib.source_remove(self._debounce_id)
            self._debounce_id = self.glib.timeout_add(100, self._debounced_write)

        def _debounced_write(self):
            self.generate_styles_css()
            self._debounce_id = 0
            return False

        def has_pending_write(self) -> bool:
            """True while a debounced styles.css regeneration is still queued."""
            return bool(self._debounce_id)

        def _get_css_files_to_import(self):
            theme = self._config_handler.get_root_setting(
                ["org.jfshell.panel", "theme", "default"], DEFAULT_THEME
            )
            theme_path = Path(
                self.path_handler.get_data_path("resources/themes/css", f"{theme}.css")
            )
            if theme_path.exists():
                yield theme_path

            for p_id, p_obj in self.plugin_loader.plugins.items():
                if p_id == MY_ID:
                    continue
                try:
                    p_dir = Path(inspect.getfile(p_obj.__class__)).parent
                    short_id = p_id.split(".")[-1]
                    for name in [
                        f"{short_id}-{theme}.css",
                        f"{short_id}.css",
                        "style.css",
                    ]:
                        local_css = p_dir / name
                        if local_css.exists():
                            yield local_css
                            break
                except Exception as e:
                    self.logger.error(f"{e}")
                    continue

            for path in list(self.manual_css_registry.values()):
                if path != self.custom_css_path:
                    yield path

        def build_imports(self):
            lines = []
            seen = set()
            new_watch = False
            for fullpath in self._get_css_files_to_import():
                if fullpath in seen:
                    continue
                if str(fullpath) not in self.monitors:
                    self.glib.idle_add(self._register_and_monitor, fullpath, False)
                    new_watch = True

                rel = self.os.path.relpath(fullpath, self.config_dir)
                lines.append(f'@import url("{rel}");')
                seen.add(fullpath)

            if new_watch:
                self.glib.timeout_add(500, self.log_monitored_files)
            return "\n".join(lines)

        def _get_injected_base_css(self):
            font_list = self.setting("font_family")
            font_stack = ", ".join([f"'{f}'" if " " in f else f for f in font_list])
            # What the quiet panel is toned towards, for a theme that has none.
            shade = "#FFFFFF" if self.mode() == theme_mode.LIGHT else "#07090a"

            return f"""/* INJECTED BASE CONFIGURATION */
:root {{
  --font-family-default: {font_stack};
  --panel-shade: {shade};
  --theme-fg-on-accent: #FFFFFF;

  /* Fallbacks for variables that plugin CSS uses but not every theme defines.
     Themes are imported after this block, so any theme that defines one of
     these wins. An undefined var() invalidates the whole declaration, which
     silently drops shadows/borders/backgrounds from widgets. */
  --font-family-system: var(--font-family-default);
  --font-family-monospace: monospace;
  --line-height-standard: 1.4;
  --line-height-comfortable: 1.6;
  --anim-standard: cubic-bezier(0.4, 0, 0.2, 1);
  --shadow-small: 0 1px 2px var(--shadow-dark);
  --color-accent-blue: var(--theme-status-accent);
  --accent-blue-light: var(--theme-status-accent);
  --color-focus-ring: var(--theme-status-accent);
  --color-shadow-hue-bleed: var(--shadow-medium);
  --color-bg-box-primary: var(--color-bg-popover);
  --radius-control-default: var(--radius-s);
  --padding-window-control-vertical: 4px;
  --padding-window-control-horizontal: 10px;
}}

* {{
  font-family: var(--font-family-default);
  color: var(--main-text);
}}

popover.background {{
  background-color: transparent;
  border: none;
}}

popover.background > contents {{
  background-color: var(--primary-bg);
}}

popover.background > arrow {{
  background-color: var(--primary-bg);
}}

/* GTK draws them black in both modes, which hides the text of a light theme. */
tooltip.background {{
  background-color: var(--color-bg-tooltip, var(--color-bg-popover));
  border: 1px solid color-mix(in srgb, var(--main-text) 15%, transparent);
}}

.box-widgets {{
  margin: -2px;
}}

.image-button {{
  -gtk-icon-size: 22px;
  color: var(--main-text);
  background-color: transparent;
}}

menubutton > button.toggle {{
  -gtk-icon-size: 22px;
}}

"""

        def generate_styles_css(self, is_startup=False):
            base_block = self._get_injected_base_css()
            import_block = self.build_imports()

            custom_import = ""
            if self.custom_css_path.exists():
                custom_import = '\n@import url("custom.css");'

            content = base_block + import_block
            if self.follows_jff():
                colors = jff_theme.css_of(self._jff_theme, self.mode())
                content += f"\n\n{colors}"
            content += custom_import
            new_hash = hashlib.md5(content.encode()).hexdigest()

            if new_hash == self._last_content_hash:
                return

            try:
                self.output_css_path.write_text(content, encoding="utf-8")
                self._last_content_hash = new_hash
                self.logger.info(
                    f"Styles.css regenerated using theme: {self._config_handler.get_root_setting(['org.jfshell.panel', 'theme', 'default'], DEFAULT_THEME)}"
                )
            except Exception as e:
                self.logger.error(f"CSS Write Error: {e}")

    return CSSGeneratorPlugin
