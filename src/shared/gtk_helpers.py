import gi
import configparser
import rapidfuzz
import os
from rapidfuzz.fuzz import token_set_ratio
from src.shared.data_helpers import DataHelpers
from src.shared.config_handler import ConfigHandler
from src.shared.command_runner import CommandRunner
from src.shared.concurrency_helper import ConcurrencyHelper
from gi.repository import Gtk, Gdk, GLib, Gio  # pyright: ignore
from typing import Any, Optional, Callable, Union

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")

# plain names that older configs hold, as the symbolic names jfshell's theme has
LEGACY_ICONS = {
    "clipboard": "edit-paste-symbolic",
    "edit-paste": "edit-paste-symbolic",
    "wifi": "network-wireless-connected-symbolic",
}


class GtkHelpers:
    def __init__(self, panel_instance):
        self.style_css_config = panel_instance.style_css_config
        self.logger = panel_instance.logger
        self.config_data = panel_instance.config_data
        self.concurrency_helper = ConcurrencyHelper(panel_instance)
        self.data_helper = DataHelpers()
        self.terminal_emulators = [
            "kitty",
            "alacritty",
            "gnome-terminal",
            "terminator",
            "tilix",
            "xterm",
            "urxvt",
            "wezterm",
            "lxterminal",
            "xfce4-terminal",
            "st",
            "rxvt",
        ]
        self.config_handler = ConfigHandler(panel_instance)
        if hasattr(panel_instance, "ipc"):
            self.command = CommandRunner(panel_instance)
        self.app_css_provider = None
        self.css_load_id = None
        # (mtime_ns, size) of the stylesheet file the provider was last fed.
        self.loaded_css_stamp = None

    def _css_stamp(self):
        """(mtime_ns, size) of the generated stylesheet, None when it is missing."""
        try:
            st = os.stat(self.config_handler.style_css_config)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def sync_css_now(self) -> bool:
        """
        Loads the stylesheet immediately if the file on disk is not the one in use.

        A write only reaches the provider after the file monitor reports it and a
        100 ms timer fires, a window in which nothing looks pending. Startup uses
        this to close that window before the panels are revealed. Returns True
        when nothing had to be loaded, i.e. the styles on screen are current.
        """
        if self._css_stamp() == self.loaded_css_stamp:
            return True
        if self.css_load_id is not None:
            GLib.source_remove(self.css_load_id)
            self.css_load_id = None
        self.load_css_from_file()
        return False

    def load_css_from_file(self):
        if self.app_css_provider is None:
            self.app_css_provider = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),  # pyright: ignore
                self.app_css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        # Stamp before loading: a write that lands during the load makes the
        # stamps differ again, so it is loaded once more instead of being missed.
        stamp = self._css_stamp()
        try:
            self.app_css_provider.load_from_file(
                Gio.File.new_for_path(self.config_handler.style_css_config)
            )
        except GLib.Error as e:
            self.logger.error(f"Error loading CSS file: {e.message}")
        self.loaded_css_stamp = stamp

    def on_css_file_changed(
        self, monitor, file, other_file, event_type: Gio.FileMonitorEvent
    ):
        if event_type == Gio.FileMonitorEvent.CHANGES_DONE_HINT:
            if self.css_load_id is not None:
                GLib.source_remove(self.css_load_id)

            def run_once_after_delay():
                self.load_css_from_file()
                self.css_load_id = None
                return GLib.SOURCE_REMOVE

            self.css_load_id = GLib.timeout_add(100, run_once_after_delay)

    def widget_exists(self, widget: Any) -> bool:
        """
        Check if the given object is a valid Gtk.Widget instance.
        Args:
            widget (Any): The object to check.
        Returns:
            bool: True if the object is a non-None Gtk.Widget; False otherwise.
        """
        return widget is not None and isinstance(widget, Gtk.Widget)

    def is_widget_ready(self, container: Any) -> bool:
        """
        Check if the container is ready for appending widgets.
        This checks whether the container:
        - Is a valid Gtk.Widget instance
        - Is realized (has an associated window)
        - Is visible
        Args:
            container (Any): The widget container to check.
        Returns:
            bool: True if the container is valid, realized, and visible; False otherwise.
        """
        if not self.widget_exists(container):
            return False
        if not Gtk.Widget.get_realized(container) or not Gtk.Widget.get_visible(
            container
        ):
            return False
        return True

    def _fit_to_bottom_bar(self, widget, plugin_name, tries=0):
        # Sizes the main icon from the real height of the bar window, not from config
        root = widget.get_root()
        height = root.get_height() if root is not None else 0
        if height <= 0:
            if tries < 25:
                GLib.timeout_add(
                    200, self._fit_to_bottom_bar, widget, plugin_name, tries + 1
                )
            return False

        from src.core.panel_mode import (
            SINGLE_BUTTON_CHROME,
            SINGLE_BUTTON_MARGIN,
            SINGLE_MIN_BUTTON_HEIGHT,
            SINGLE_PANEL_CHROME,
        )

        button_height = max(
            height - SINGLE_PANEL_CHROME - 2 * SINGLE_BUTTON_MARGIN,
            SINGLE_MIN_BUTTON_HEIGHT,
        )
        # Fill the button like the taskbar icons do, never below the stock 22px
        icon_size = max(button_height - SINGLE_BUTTON_CHROME, 22)
        image = widget.get_child()
        if hasattr(image, "set_pixel_size"):
            image.set_pixel_size(icon_size)
        widget.set_size_request(button_height, button_height)
        widget.set_valign(Gtk.Align.CENTER)
        self.logger.info(
            f"{plugin_name}: bar height {height}, button {button_height}, icon {icon_size}"
        )
        return False

    def set_plugin_main_icon(self, widget: Gtk.Widget, plugin_name, icon_name):
        """
        Sets the main icon using either a configured pixel size or natural size allocation.
        """
        fallback_icons = self.config_handler.get_root_setting(
            [plugin_name, "fallback_main_icons"], None
        )

        # Retrieve custom size from config, default to -1 (natural size)
        icon_size = self.config_handler.get_root_setting(
            [plugin_name, "main_icon_size"], None
        )

        if icon_size is None:
            self.config_handler.set_root_setting([plugin_name, "main_icon_size"], -1)
            icon_size = -1

        # Auto size (-1) in a bottom bar: fit icon and button once the bar is on screen
        container = self.config_handler.get_root_setting([plugin_name, "container"], "")
        if (
            isinstance(icon_size, (int, float))
            and icon_size <= 0
            and str(container).startswith("bottom")
        ):
            widget.connect("map", self._fit_to_bottom_bar, plugin_name, 0)

        icon_name = self.icon_exist(icon_name, fallback_icons)

        if icon_name:
            # Set the icon name on the button/widget
            widget.set_icon_name(icon_name)  # pyright: ignore

            # Access the internal Gtk.Image
            image = widget.get_child()
            if hasattr(image, "set_pixel_size"):
                # Apply the configured size (specific integer or -1 for natural)
                image.set_pixel_size(icon_size)

                # Maintain fill alignment to respect panel constraints
                image.set_valign(Gtk.Align.FILL)
                image.set_halign(Gtk.Align.FILL)
        else:
            self.logger.warning(f"Could not find icon for plugin: {plugin_name}")

        self.add_cursor_effect(widget)

    def icon_exist(self, argument: str, fallback_icons: list[str] | None = None) -> str:
        """
        Check if an icon exists based on the given application identifier, using a tiered search strategy.
        Args:
            argument (str): The application name or identifier to search for.
            fallback_icons (list, optional): A list of fallback icon names to check.
        Returns:
            str: The name of the matching icon if found, or "image-missing" otherwise.
        """
        if not hasattr(self, "icon_cache"):
            self.icon_cache = {}

        if argument in self.icon_cache:
            return self.icon_cache[argument]

        icon_theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())  # pyright: ignore

        # --- FLATPAK COMPATIBILITY INJECTION ---
        if os.path.exists("/.flatpak-info") and not getattr(
            self, "_icon_path_injected", False
        ):
            current_paths = list(icon_theme.get_search_path())
            host_paths = [
                "/run/host/usr/share/icons",
                "/run/host/usr/local/share/icons",
                os.path.expanduser("~/.local/share/icons"),
            ]
            injected = False
            for hp in host_paths:
                if os.path.isdir(hp) and hp not in current_paths:
                    current_paths.append(hp)
                    injected = True

            if injected:
                icon_theme.set_search_path(current_paths)
            self._icon_path_injected = True
        # ---------------------------------------

        if not isinstance(argument, str) or not argument.strip():
            return "image-missing"
        argument = LEGACY_ICONS.get(argument, argument)

        # 1. Exact Match Priority (including Reverse Domain Names)
        if icon_theme.has_icon(argument):
            self.icon_cache[argument] = argument
            return argument

        norm_arg = self.normalize_name(argument)

        # 2. Fallback Icons Priority
        if fallback_icons is not None:
            for icon in fallback_icons:
                if icon and icon_theme.has_icon(icon):
                    self.icon_cache[argument] = icon
                    return icon

        try:
            # 3. GIO Application ID Matching
            gio_icon_list = getattr(self, "gio_icon_list", [])
            for app_info in gio_icon_list:
                app_id = app_info.get_id()
                if not app_id:
                    continue

                # Check full ID match first (e.g., com.github.user.repo)
                clean_app_id = app_id.replace(".desktop", "")
                if argument == clean_app_id or norm_arg == self.normalize_name(
                    clean_app_id
                ):
                    icon = app_info.get_icon()
                    icon_name = self.extract_icon_name(icon)
                    if icon_name:
                        res = icon_name.lower()
                        self.icon_cache[argument] = res
                        return res

                # Check base name match
                base_app_name = clean_app_id.split(".")[-1]
                if norm_arg == self.normalize_name(base_app_name):
                    icon = app_info.get_icon()
                    icon_name = self.extract_icon_name(icon)
                    if icon_name:
                        res = icon_name.lower()
                        self.icon_cache[argument] = res
                        return res

            # 4. Pattern Matching
            patterns = [
                norm_arg,
                f"{norm_arg}-symbolic",
                f"org.{norm_arg}.Desktop",
                f"{norm_arg}-desktop",
                f"application-x-{norm_arg}",
                f"system-{norm_arg}",
                f"utility-{norm_arg}",
            ]
            for pattern in patterns:
                if icon_theme.has_icon(pattern):
                    self.icon_cache[argument] = pattern
                    return pattern

            # 5. Fuzzy Search
            # get_icon_names() allocates thousands of strings and the
            # normalization below is pure Python, build both once.
            if getattr(self, "_all_icons_cache", None) is None:
                self._all_icons_cache = icon_theme.get_icon_names()
                self._norm_icons_cache = [
                    rapidfuzz.utils.default_process(n) for n in self._all_icons_cache
                ]
            all_icons = self._all_icons_cache
            # Choices are already normalized, so the scorers need no processor
            # (it used to re-normalize every icon name once per scorer).
            query = rapidfuzz.utils.default_process(norm_arg)
            fuzzy_scorers = [
                rapidfuzz.fuzz.token_set_ratio,
                rapidfuzz.fuzz.partial_ratio,
                rapidfuzz.fuzz.ratio,
            ]

            best_match_name = None
            highest_score = 0
            for scorer in fuzzy_scorers:
                match = rapidfuzz.process.extractOne(
                    query=query,
                    choices=self._norm_icons_cache,
                    scorer=scorer,
                    processor=None,
                    score_cutoff=75,
                )
                if match and match[1] > highest_score:
                    highest_score = match[1]
                    best_match_name = all_icons[match[2]]

            if best_match_name:
                self.icon_cache[argument] = best_match_name
                return best_match_name

            # 6. Substring Match
            for icon_name, norm_icon in zip(all_icons, self._norm_icons_cache):
                if norm_arg in norm_icon or norm_icon in norm_arg:
                    self.icon_cache[argument] = icon_name
                    return icon_name

            self.icon_cache[argument] = "image-missing"
            return "image-missing"

        except Exception as e:
            self.logger.error(
                f"Error resolving icon for {argument}: {e}", exc_info=True
            )
            self.icon_cache[argument] = "image-missing"
            return "image-missing"

    def update_widget(self, function_method: Callable[..., None], *args: Any) -> None:
        """
        Schedule a widget update to run in the main GTK thread using GLib.idle_add.
        Args:
            function_method (Callable): The callable method to execute.
            *args (Any): Variable-length argument list for the callable.
        """
        GLib.idle_add(function_method, *args)

    def update_widget_safely(self, method: Callable[..., None], *args: Any) -> bool:
        """
        Safely call a method with provided arguments if all validations pass.
        Ensures the operation is performed on the main thread using GLib.idle_add.
        Args:
            method: The callable method to invoke (e.g., container.append or set_layer_position_exclusive).
            *args: Arguments to pass to the method.
        Returns:
            bool: True if the method was successfully called, False otherwise.
        """
        if args:
            first_arg = args[0]
            if isinstance(first_arg, Gtk.Widget):
                if first_arg is None or not isinstance(first_arg, Gtk.Widget):
                    self.logger.error("Error: Invalid widget provided")
                    return False
                if first_arg.get_parent():
                    self.logger.warning(
                        "Widget already has a parent. Skipping operation."
                    )
                    return False
        try:
            self.update_widget(method, *args)
        except Exception as e:
            self.logger.error(f"Error calling method {method.__name__}: {e}")
            return False
        return True

    def normalize_name(self, name: str) -> str:
        """Normalize icon/app names for comparison."""
        if isinstance(name, list):
            self.logger.error(f"Icon name is not str, type list found. {name}")
            return name[0].lower().strip()
        return name.lower().strip()

    def extract_icon_name(self, icon) -> str:
        """Extract the icon name from a Gio.Icon object."""
        if hasattr(icon, "get_names") and callable(icon.get_names):
            names = icon.get_names()
            if names:
                return names[0]  # pyright: ignore
        if hasattr(icon, "get_name") and callable(icon.get_name):
            return icon.get_name()  # pyright: ignore
        return ""

    def search_str_inside_file(self, file_path: str, word: str) -> bool:
        """
        Search for a formatted string inside a file.
        This function looks for the pattern 'name=<word>' (case-insensitive)
        within the specified file.
        Args:
            file_path (str): Path to the file to search in.
            word (str): The word to search for, formatted as 'name=<word>'.
        Returns:
            bool: True if the pattern is found, False otherwise.
        """
        try:
            with open(file_path, "r", encoding="utf-8") as file:
                content = file.read().lower()
                return f"name={word.lower()}" in content
        except Exception as e:
            self.logger.warning(f"Error reading file '{file_path}': {e}")
            return False

    def find_steam_icon(self, app_id: str) -> Optional[str]:
        """
        Searches for a Steam-related .desktop file that matches the app_id
        using StartupWMClass and fuzzy matching, returning its icon name.
        Args:
            app_id (str): The window manager class of the application.
        Returns:
            Optional[str]: The icon name if found, otherwise None.
        """
        if "steam_app_" in app_id:
            steam_icon = app_id.replace("steam_app_", "steam_icon_")
            return steam_icon
        desktop_dir = os.path.expanduser("~/.local/share/applications")
        if not os.path.isdir(desktop_dir):
            return None
        best_match = None
        best_score = 0
        app_id_lower = app_id.lower()
        for filename in os.listdir(desktop_dir):
            if not filename.endswith(".desktop"):
                continue
            desktop_file_path = os.path.join(desktop_dir, filename)
            try:
                parser = configparser.ConfigParser(interpolation=None)
                parser.read(desktop_file_path)
                if "Desktop Entry" in parser:
                    desktop_entry = parser["Desktop Entry"]
                    if "Exec" in desktop_entry and desktop_entry[
                        "Exec"
                    ].lower().startswith("steam"):
                        current_score = 0
                        if (
                            "StartupWMClass" in desktop_entry
                            and desktop_entry["StartupWMClass"].lower() == app_id_lower
                        ):
                            current_score = 100
                        else:
                            desktop_name = desktop_entry.get("Name", "")
                            filename_without_ext = os.path.splitext(filename)[0]
                            score_name = token_set_ratio(
                                app_id_lower, desktop_name.lower()
                            )
                            score_filename = token_set_ratio(
                                app_id_lower, filename_without_ext.lower()
                            )
                            current_score = max(score_name, score_filename)
                        if current_score > best_score:
                            best_score = current_score
                            best_match = desktop_file_path
            except (configparser.Error, UnicodeDecodeError) as e:
                self.logger.warning(f"Failed to parse desktop file {filename}: {e}")
                continue
        if best_match and best_score > 80:
            try:
                parser = configparser.ConfigParser(interpolation=None)
                parser.read(best_match)
                if "Desktop Entry" in parser and "Icon" in parser["Desktop Entry"]:
                    icon_name = parser["Desktop Entry"]["Icon"]
                    if self.icon_exist(icon_name):
                        self.logger.info(
                            f"Using Steam icon '{icon_name}' from best match '{os.path.basename(best_match)}' with score {best_score}"
                        )
                        return icon_name
            except (configparser.Error, UnicodeDecodeError) as e:
                self.logger.warning(
                    f"Failed to parse best match file {best_match}: {e}"
                )
        return None

    def get_icon(self, app_id: str, initial_title: str, title: str) -> Optional[str]:
        """
        Retrieve an appropriate icon name based on window metadata.
        Args:
            app_id (str): The window manager class of the application.
            initial_title (str): The original title of the window.
            title (str): The current title of the window.
        Returns:
            Optional[str]: The icon name if found, otherwise None.
        """
        app_id = app_id.lower()
        initial_title = initial_title.lower()
        title = title.lower()
        steam_icon = self.find_steam_icon(app_id)
        if steam_icon:
            return steam_icon
        filtered_title = self.filter_utf_for_gtk(title)
        first_word = filtered_title.split()[0] if filtered_title else ""
        if filtered_title != app_id:
            for terminal in self.terminal_emulators:
                if terminal in app_id and terminal not in filtered_title:
                    title_icon = self.icon_exist(first_word or initial_title)
                    if title_icon != "image-missing":
                        return title_icon
        web_apps = {
            "msedge",
            "microsoft-edge",
            "microsoft-edge-dev",
            "microsoft-edge-beta",
        }
        if any(app in app_id.lower() for app in web_apps):
            desk_local = self.search_local_desktop(initial_title)
            if desk_local and desk_local.lower().endswith("-default.desktop"):
                base_name, _ = os.path.splitext(os.path.basename(desk_local))
                if base_name.lower().startswith("msedge-"):
                    return base_name
            else:
                return self.icon_exist("microsoft-edge")
        found_icon = self.icon_exist(app_id)
        if found_icon:
            return found_icon

    def filter_utf_for_gtk(self, byte_string: Union[bytes, str]) -> str:
        """
        Safely decode a byte string to UTF-8, handling all encoding issues, with priority to UTF-8.
        Args:
            byte_string (Union[bytes, str]): The input byte string or already decoded string.
        Returns:
            str: The decoded string with invalid characters replaced or ignored.
        """
        try:
            if isinstance(byte_string, str):
                return byte_string.lower()
            if isinstance(byte_string, bytes):
                encodings = [
                    "utf-8",
                    "utf-16",
                    "utf-32",
                    "utf-16-le",
                    "utf-16-be",
                    "utf-32-le",
                    "utf-32-be",
                ]
                for encoding in encodings:
                    try:
                        self.logger.debug(f"Attempting to decode using {encoding}...")
                        return byte_string.decode(encoding, errors="replace")
                    except UnicodeDecodeError as e:
                        self.logger.warning(
                            f"Failed to decode using {encoding}. Details: {e}"
                        )
                self.logger.info(
                    "All UTF decoding attempts failed, falling back to 'latin-1'."
                )
                return byte_string.decode("latin-1", errors="replace").lower()
        except Exception as e:
            self.logger.error(
                f"Unexpected error while filtering UTF for GTK: {byte_string} and {e}",
                exc_info=True,
                extra={"input_type": type(byte_string).__name__},
            )
            return ""

    def add_cursor_effect(self, widget):
        from gi.repository import Gtk, Gdk, GLib
        import math

        motion = Gtk.EventControllerMotion()
        widget._cursor_anim_id = None
        widget._watchdog_id = None

        def on_tick(widget, frame_clock):
            duration = 300000.0  # 300ms in microseconds
            elapsed = frame_clock.get_frame_time() - widget._anim_start_time
            if elapsed > duration:
                widget.set_opacity(1.0)
                widget._cursor_anim_id = None
                return False
            # Pulse effect: 1.0 -> 0.7 -> 1.0
            intensity = math.sin((elapsed / duration) * math.pi)
            widget.set_opacity(1.0 - (0.3 * intensity))
            return True

        def handle_event(controller, *args):
            # Distinguish event type based on argument count (enter has x,y)
            is_enter = len(args) > 1

            # Cleanup existing timers/callbacks
            if widget._cursor_anim_id is not None:
                widget.remove_tick_callback(widget._cursor_anim_id)
                widget._cursor_anim_id = None
            if widget._watchdog_id:
                GLib.source_remove(widget._watchdog_id)
                widget._watchdog_id = None

            if is_enter:
                widget.set_cursor(Gdk.Cursor.new_from_name("pointer", None))
                clock = widget.get_frame_clock()
                if clock:
                    widget._anim_start_time = clock.get_frame_time()
                    widget._cursor_anim_id = widget.add_tick_callback(on_tick)

                # Watchdog: Force recovery to 1.0 opacity after 500ms
                widget._watchdog_id = GLib.timeout_add(
                    500,
                    lambda: [
                        widget.set_opacity(1.0),
                        setattr(widget, "_watchdog_id", None),
                        False,
                    ][2],
                )
            else:
                widget.set_cursor(None)
                widget.set_opacity(1.0)
                widget.unset_state_flags(
                    Gtk.StateFlags.FOCUSED | Gtk.StateFlags.SELECTED
                )

        motion.connect("enter", handle_event)
        motion.connect("leave", handle_event)
        widget.add_controller(motion)

    def create_button(
        self,
        icon_name: str,
        cmd: str,
        class_style: str,
        use_label: bool = False,
        use_function: Optional[Callable] = None,
        use_args: Optional[Any] = None,
    ) -> Optional[Gtk.Button]:
        """Creates a Gtk.Button with strictly constrained sizing and click handling.

        Args:
            icon_name: The name of the icon or label text.
            cmd: The command to execute. Use "NULL" to disable the button.
            class_style: The CSS class to apply.
            use_label: Whether to use a label instead of an icon.
            use_function: A function to execute on button click.
            use_args: Arguments to pass to the custom function.

        Returns:
            The configured Gtk.Button or None if validation fails.
        """
        try:
            if not icon_name:
                self.logger.error("Invalid input: icon_name must be provided.")
                return None

            valid_icon = self.icon_exist(icon_name)
            button = Gtk.Button()

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            box.set_halign(Gtk.Align.CENTER)
            box.set_valign(Gtk.Align.CENTER)
            box.set_hexpand(False)
            box.set_vexpand(False)

            if use_label:
                child = Gtk.Label(label=valid_icon)
            else:
                child = Gtk.Image.new_from_icon_name(valid_icon)

            child.set_hexpand(False)
            child.set_vexpand(False)
            box.append(child)
            button.set_child(box)

            if class_style:
                button.add_css_class(class_style)
                box_class_name = f"box-{class_style}"
                box.add_css_class(box_class_name)

            if cmd == "NULL":
                button.set_sensitive(False)
                return button

            handler = (
                (lambda *_: use_function(use_args))
                if use_function
                else (lambda *_: self.command.run(cmd))
            )
            button.connect("clicked", handler)

            return button

        except Exception as e:
            self.logger.error(f"Error creating button: {e}", exc_info=True)
            return None

    def search_local_desktop(self, initial_title: str) -> Optional[str]:
        """
        Search for a desktop file matching the given title in the webapps directory.
        This function scans `.desktop` files in the `self.webapps_applications` directory,
        checking if their filename starts with specific prefixes (chrome, msedge, FFPWA-).
        It then searches for the given title inside each file and returns the first match.
        Args:
            initial_title (str): The title to search for inside the desktop files.
        Returns:
            Optional[str]: The matched desktop file name if found, otherwise None.
        """
        for deskfile in os.listdir(self.config_handler.webapps_applications):
            if not deskfile.startswith(("chrome", "msedge", "FFPWA-")):
                continue
            webapp_path = os.path.join(
                self.config_handler.webapps_applications, deskfile
            )
            if self.search_str_inside_file(webapp_path, initial_title.lower()):
                return deskfile
        return None

    def remove_widget(self, widget: Any) -> bool:
        """
        Safely remove a widget from its parent using .unparent().
        Args:
            widget (Any): The widget to remove. Must be a Gtk.Widget instance.
        Returns:
            bool: True if the widget was successfully unparented, False otherwise.
        """
        if not isinstance(widget, Gtk.Widget):
            self.logger.error("Invalid widget provided for removal.")
            return False
        parent = widget.get_parent()
        if not parent:
            self.logger.warning("Widget has no parent. Skipping removal.")
            return False
        try:
            widget.unparent()
            self.logger.debug(f"Successfully unparented widget: {widget}")
            return True
        except Exception as e:
            self.logger.error(
                f"Failed to unparent widget: {widget} - Error: {e}", exc_info=True
            )
            return False

    def create_popover(
        self,
        parent_widget,
        css_class: str = "plugin-default-popover",
        has_arrow: bool = False,
        closed_handler=None,
        visible_handler=None,
        offset=(0, 5),
        use_scrolled: bool = False,
        use_listbox: bool = False,
        max_height: int = 500,
        min_width: int = 340,
    ):
        """
        Creates and configures a standard Gtk.Popover with size constraints.
        """
        popover = Gtk.Popover()
        popover.add_css_class(css_class)
        popover.set_has_arrow(has_arrow)
        popover.set_autohide(True)

        x, y = offset
        popover.set_offset(x, y)

        popover.connect(
            "closed",
            lambda _: parent_widget.unset_state_flags(
                Gtk.StateFlags.FOCUSED | Gtk.StateFlags.ACTIVE
            ),
        )

        if closed_handler:
            popover.connect("closed", closed_handler)
        if visible_handler:
            popover.connect("notify::visible", visible_handler)

        popover.set_parent(parent_widget)

        if not use_scrolled:
            return popover

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        # Crucial for enforcing the height limit in GTK4
        scrolled.set_propagate_natural_height(True)
        scrolled.set_max_content_height(max_height)
        scrolled.set_min_content_width(min_width)

        listbox = None
        if use_listbox:
            listbox = Gtk.ListBox()
            listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(listbox)

        popover.set_child(scrolled)
        return (popover, scrolled, listbox)

    def create_popover_button(
        self,
        icon_name: str,
        popover_widget: Gtk.Popover,
        css_class: Optional[str] = None,
        button_instance: Optional[Gtk.Button] = None,
        pixel_size: int = 18,
    ) -> Gtk.Button:
        """
        Configures a Gtk.Button to manage a Gtk.Popover manually with surface safety.
        """
        button = button_instance if button_instance else Gtk.Button()

        if css_class:
            button.add_css_class(css_class)

        icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        icon_box.set_halign(Gtk.Align.CENTER)
        icon_box.set_valign(Gtk.Align.CENTER)
        icon_box.set_hexpand(False)
        icon_box.set_vexpand(False)

        valid_icon = self.icon_exist(icon_name)
        icon_image = Gtk.Image.new_from_icon_name(valid_icon)
        icon_image.set_pixel_size(pixel_size)
        icon_image.set_hexpand(False)
        icon_image.set_vexpand(False)

        icon_box.append(icon_image)
        button.set_child(icon_box)

        popover_widget.set_parent(button)
        popover_widget.set_autohide(True)
        self.add_cursor_effect(button)

        def on_button_clicked(btn):
            if popover_widget.get_visible():
                popover_widget.popdown()
            else:
                popover_widget.popup()

        button.connect("clicked", on_button_clicked)

        return button

    def create_async_button(self, label: str, callback, css_class: str) -> Gtk.Button:
        """
        Creates a Gtk.Button, connects its 'clicked' signal to an asynchronous
        task wrapper, and applies an optional CSS class.
        """
        button = Gtk.Button(label=label)
        button.connect(
            "clicked",
            lambda *args: self.concurrency_helper.run_in_async_task(callback()),
        )
        if css_class:
            button.add_css_class(css_class)
        return button

    def create_dashboard_popover(
        self,
        parent_widget,
        popover_closed_handler,
        popover_visible_handler,
        action_handler,
        button_config: dict,
        module_name: str = "",
        max_children_per_line: int = 3,
    ):
        """
        Creates and configures a reusable dashboard popover containing a Gtk.Stack
        of categorized Gtk.FlowBox widgets, based on the provided configuration.
        Args:
            parent_widget: The widget the popover is attached to.
            popover_closed_handler: The callback function for popover closure.
            popover_visible_handler: The callback function for popover visibility.
            action_handler: The callback function for button clicks.
            button_config (dict): A dict defining buttons:
                                  { "Label": {"icons": ["name1"], "summary": "...", "category": "..."} }
            module_name (str): A prefix for CSS classes to avoid conflicts.
            max_children_per_line (int): Max number of buttons per row.
        Returns:
            Gtk.Popover: The fully configured dashboard popover.
        """
        prefixed_css_class = f"{module_name}-popover"
        prefixed_label_class = f"{module_name}-label"
        prefixed_summary_class = f"{module_name}-summary"
        prefixed_stack_class = f"{module_name}-stack"
        prefixed_icon_vbox_class = f"{module_name}-icon-vbox"
        prefixed_button_class = f"{module_name}-button"
        popover_dashboard = self.create_popover(
            parent_widget=parent_widget,
            css_class=prefixed_css_class,
            has_arrow=False,
            closed_handler=popover_closed_handler,
            visible_handler=popover_visible_handler,
        )
        categorized_buttons = {}
        for label, config in button_config.items():
            category = config.get("category", "General")
            if category not in categorized_buttons:
                categorized_buttons[category] = []
            categorized_buttons[category].append((label, config))
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        stack = Gtk.Stack()
        stack.add_css_class(prefixed_stack_class)
        for category, items in categorized_buttons.items():
            flowbox = Gtk.FlowBox(
                homogeneous=True,
                valign=Gtk.Align.START,
                margin_start=15,
                margin_end=15,
                margin_top=10,
                margin_bottom=15,
                max_children_per_line=max_children_per_line,
                selection_mode=Gtk.SelectionMode.NONE,
            )
            for label, config in items:
                icon_name = self.icon_exist(
                    config.get("icons", [None])[0],
                    config.get("icons", [None, None])[1:],
                )
                icon_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                icon_vbox.add_css_class(prefixed_icon_vbox_class)
                if icon_name:
                    icon = Gtk.Image.new_from_icon_name(icon_name)
                    icon.set_icon_size(Gtk.IconSize.LARGE)
                    icon_vbox.append(icon)
                name_label = Gtk.Label(label=label)
                name_label.add_css_class(prefixed_label_class)
                icon_vbox.append(name_label)
                summary_label = Gtk.Label(label=config.get("summary", ""))
                summary_label.add_css_class(prefixed_summary_class)
                icon_vbox.append(summary_label)
                button = Gtk.Button(child=icon_vbox, has_frame=False)
                button.add_css_class(prefixed_button_class)
                button.connect("clicked", action_handler, label)
                self.add_cursor_effect(button)
                flowbox.append(button)
            stack.add_titled(flowbox, category.replace("_", " "), category)
        if len(categorized_buttons) > 1:
            stack_switcher = Gtk.StackSwitcher()
            stack_switcher.set_stack(stack)
            stack_switcher.set_margin_top(10)
            stack_switcher.set_margin_start(10)
            stack_switcher.set_margin_end(10)
            main_box.append(stack_switcher)
            main_box.append(Gtk.Separator(margin_top=5, margin_bottom=5))
        main_box.append(stack)
        popover_dashboard.set_child(main_box)
        popover_dashboard.popup()
        return popover_dashboard
