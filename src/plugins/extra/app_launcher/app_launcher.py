def get_plugin_metadata(panel):
    """
    Returns the metadata for the App Launcher plugin.
    """
    about = "The application launcher: pinned and recent apps, every app, a search that picks the best match, Flathub, and the settings, lock and power buttons."
    id = "org.jfshell.plugin.app_launcher"
    return {
        "id": id,
        "name": "App Launcher",
        "version": "2.0.0",
        "enabled": True,
        "index": 1,
        "priority": 987,
        # Not user-placeable: the dock_taskbar plugin embeds the button.
        "container": "background",
        "deps": ["css_generator"],
        "description": about,
    }


def get_plugin_class():
    """
    Dynamically imports dependencies and returns the AppLauncher class.
    """
    import distro
    import os
    import gi
    import shlex
    import shutil

    from src.core.panel_mode import get_panel_mode, other_panel_mode, set_panel_mode
    from src.plugins.core._base import BasePlugin
    from src.shared.theme_mode import DARK
    from ._apps import by_name, first_pins, new_hits, recent_apps, search
    from ._database import RecentAppsDatabase
    from ._discover import PER_LIST, Discover
    from ._own_icon import FOLDER as JFF_ICON_FOLDER, ICONS as JFF_ICONS
    from ._scanner import AppScanner
    from ._menu import AppMenuHandler
    from ._remote_apps import RemoteApps
    from ._view import LauncherView

    # WebKit is optional: it only powers the Flathub Store window. Without it
    # the launcher still loads and the Flathub Store button is left out.
    try:
        gi.require_version("WebKit", "6.0")
        from ._browser import FlathubBrowser
    except (ValueError, ImportError):
        FlathubBrowser = None

    SEARCH_DELAY_MS = 350
    # The shortest text Flathub is asked for
    STORE_MIN_LETTERS = 3
    STORE_SHOWN = 3
    ROWS_AT_HOME = 2
    TRENDING = "trending"
    # How long a list is shown before the saved one is looked at again
    LIST_SECONDS = 1800

    class AppLauncher(BasePlugin):
        """
        Plugin class for the application launcher interface.
        """

        def __init__(self, panel_instance):
            """
            Initializes the launcher settings, scanner, database, menu handler and UI.
            """
            super().__init__(panel_instance)
            if FlathubBrowser is None:
                self.logger.warning(
                    "AppLauncher: WebKit 6.0 is not available, "
                    "the Flathub Store option is disabled."
                )

        def on_start(self):
            """Triggered when the plugin starts. Initializes UI and database."""
            self.dock_side = str(
                self.config_handler.get_root_setting(
                    ["org.jfshell.plugin.dock_taskbar", "panel", "position"], "bottom"
                )
            ).lower()
            self.container = f"{self.dock_side}-panel-center"
            self.panel_window = self.panel_for_container(self.container)
            # Popovers must open away from the panel edge they are attached to
            self.search_timeout_id = None
            self.popover_width = self.setting(["layout", "popover_width"])
            self.popover_height = self.setting(["layout", "popover_height"])
            self.max_apps_per_row = self.setting(["layout", "max_apps_per_row"])
            self.max_recent_apps_db = self.setting(["behavior", "max_recent_apps_db"])
            # The jff icon is the default when it is installed for the user.
            data_home = self.os.path.expanduser(
                self.os.environ.get("XDG_DATA_HOME") or "~/.local/share"
            )
            # A system install (make install PREFIX=/usr) puts it under XDG_DATA_DIRS.
            data_dirs = [data_home] + (
                self.os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
            ).split(":")
            icon_dirs = [
                self.os.path.join(d, "icons", "hicolor", "scalable", "apps")
                for d in data_dirs
                if d
            ]
            default_icon = "start-here"
            for icon_file in ("jff-start", "jff-start-symbolic"):
                if any(
                    self.os.path.isfile(self.os.path.join(d, icon_file + ".svg"))
                    for d in icon_dirs
                ):
                    default_icon = icon_file
                    break
            self.main_icon = self.setting(["main_icon"], default_icon)

            # System Action Commands
            self.exit_panel_command = self.setting(["commands", "exit_panel"])
            self.logout_command = self.setting(["commands", "logout"])
            self.shutdown_command = self.setting(["commands", "shutdown"])
            self.suspend_command = self.setting(["commands", "suspend"])
            self.reboot_command = self.setting(["commands", "reboot"])
            self.lock_command = self.setting(["commands", "lock_screen"])
            self.jff_settings_command = self.setting(["commands", "jff_settings"])
            distributor_id = distro.id()
            distributor_logo_fallback_icons = [
                f"distributor-{distributor_id}",
                f"{distributor_id}-logo",
                f"{distributor_id}_logo",
                f"distributor_{distributor_id}",
                f"logo{distributor_id}",
                f"{distributor_id}logo",
            ]
            self.fallback_main_icons = self.setting(["fallback_main_icons"], distributor_logo_fallback_icons)

            self.scanner = AppScanner()
            self.menu_handler = AppMenuHandler(self)
            self.remote_apps = RemoteApps(self.menu_handler.pkg_helper)
            self.discover = Discover(
                self.logger, self.path_handler.get_cache_path("flathub")
            )
            self.lists = {}  # name of a list of Flathub -> its apps
            self.lists_loading = set()
            self.lists_read = {}  # name -> when it was asked for last
            self.show_trending = bool(self.setting(["behavior", "show_trending"]))
            self.popover_launcher = None
            self.view = None
            self.all_apps = {}
            self.appmenu = self.gtk.Button()
            self.db_path = self.path_handler.get_data_path("db/appmenu/recent_apps.db")

            self.recent_db = RecentAppsDatabase(
                db_path=self.db_path,
                max_recent=self.max_recent_apps_db,
                time_handler=self.time,
            )

            self.dockbar_id = "org.jfshell.plugin.dock_taskbar"
            icons = self.gtk.IconTheme.get_for_display(self.appmenu.get_display())
            icons.add_search_path(str(JFF_ICON_FOLDER))
            self.icon_name = self._gtk_helper.icon_exist(
                self.main_icon, self.fallback_main_icons
            )
            # The dock puts its own image in the button and follows the mode.
            self.appmenu.set_icon_name(
                self.icon_for(self.plugins["css_generator"].mode())
            )
            self.show_ignored = bool(self.setting(["behavior", "show_ignored"]))
            self.only_flatpak = bool(self.setting(["behavior", "only_flatpak"]))
            self.main_widget = (self.appmenu, "append")
            self._create_recent_apps_table()
            self.create_menu_popover_launcher()
            # The popover is built on first use (ensure_popover_launcher): scanning
            # every .desktop file and building the page would slow the startup.
            self.plugins["css_generator"].install_css("app-launcher.css")

        def icon_for(self, mode):
            """The icon of the button on a dark or light panel. The tile of jff's own
            icon is light, so a light panel gets the dark one; a chosen icon stays."""
            if self.main_icon != JFF_ICONS[DARK]:
                return self.icon_name
            return JFF_ICONS[mode]

        def _create_recent_apps_table(self):
            """Ensures the database table is ready."""
            self.recent_db.initialize_schema()

        def close(self):
            """Closes the database connection on plugin shutdown."""
            self.recent_db.disconnect()

        def create_menu_popover_launcher(self):
            """Configures the launcher button click handler."""
            self.appmenu.connect("clicked", self.open_popover_launcher)
            self.appmenu.add_css_class("app-launcher-menu-button")
            self.gtk_helper.add_cursor_effect(self.appmenu)

        def create_popover_launcher(self):
            """Constructs the popover UI."""
            self.popover_launcher = self._create_and_configure_popover()
            buttons = []
            if FlathubBrowser is not None:
                buttons.append("store")
            if self._jff_settings_available():
                buttons.append("jff_settings")
            self.view = LauncherView(
                self.on_action,
                self.menu_handler.open,
                self.gtk_helper.add_cursor_effect,
                columns=max(3, int(self.max_apps_per_row)),
                height=int(self.popover_height),
                buttons=buttons,
                filters={
                    "show_ignored": self.show_ignored,
                    "only_flatpak": self.only_flatpak,
                },
                other_mode=other_panel_mode(get_panel_mode(self._config_handler)),
            )
            self.view.set_size_request(int(self.popover_width), -1)
            self.popover_launcher.set_child(self.view)
            return self.popover_launcher

        def _create_and_configure_popover(self):
            """Creates and returns the popover widget."""
            popover = self.create_popover(
                parent_widget=self.appmenu,
                css_class="app-launcher-popover",
                has_arrow=False,
                closed_handler=self.popover_is_closed,
                visible_handler=self.popover_is_open,
                offset={"bottom": (0, -5)}.get(self.dock_side, (0, 5)),
            )
            side_position = {
                "bottom": self.gtk.PositionType.TOP,
            }.get(self.dock_side)
            if side_position is not None:
                popover.set_position(side_position)
            return popover

        def open_store(self):
            """Opens the Flathub Store window."""
            if FlathubBrowser is None:
                return
            # Initialize the window instance only when needed
            if not hasattr(self, "_flathub_win") or self._flathub_win is None:
                self._flathub_win = FlathubBrowser(self)

            self._flathub_win.present()

        def _jff_settings_available(self) -> bool:
            """Whether the program of the jff Settings command is installed."""
            try:
                program = shlex.split(self.jff_settings_command)[0]
            except (IndexError, ValueError):
                return False
            return shutil.which(program) is not None

        # ---- What the user does ------------------------------------------

        def on_action(self, action, value):
            """Everything the page asks for goes through here."""
            if action == "search":
                self.on_search(value)
                return
            if action == "filter":
                self.on_filter(*value)
                return
            if action == "discover":
                self.load_list(value)
                return
            if self.popover_launcher:
                self.popover_launcher.popdown()
            if action == "open":
                self.open_app(value)
            elif action == "install":
                self.install_remote_app(value)
            elif action != "close":
                self.run_system_action(action)

        def run_system_action(self, action):
            """The settings, lock and power buttons."""
            commands = {
                "lock": self.lock_command,
                "suspend": self.suspend_command,
                "logout": self.logout_command,
                "reboot": self.reboot_command,
                "shutdown": self.shutdown_command,
                "exit_panel": self.exit_panel_command,
            }
            if action == "store":
                self.open_store()
            elif action == "settings":
                control_center = self.plugins.get("control_center")
                if control_center:
                    control_center.do_activate()
            elif action == "restart_panel":
                self.restart_panel()
            elif action == "panel_mode":
                self.change_panel_mode()
            elif action == "jff_settings":
                self.start(self.jff_settings_command, detached=True)
            else:
                self.start(commands[action])

        def start(self, command, detached=False):
            try:
                self.subprocess.Popen(
                    shlex.split(command), start_new_session=detached
                )
            except (OSError, ValueError) as e:
                self.logger.error(f"AppLauncher: {command!r} failed: {e}")

        def change_panel_mode(self):
            """Goes to the other layout, which takes a restart of the panel."""
            other = other_panel_mode(get_panel_mode(self._config_handler))
            if set_panel_mode(self._config_handler, other):
                self._panel_instance.restart_shell()

        def restart_panel(self):
            """Starts the panel again from its own run.py."""
            run_script = os.path.join(self.path_handler.get_root_path(), "run.py")
            restart_cmd = f"nohup python {run_script} > /dev/null 2>&1 &"
            cmd_list = ["bash", "-c", f"({restart_cmd}) & disown"]
            if os.path.exists("/.flatpak-info"):
                cmd_list = ["flatpak-spawn", "--host"] + cmd_list
            try:
                self.run_cmd(shlex.join(cmd_list))
            except Exception as e:
                self.logger.error(f"AppLauncher: Panel Restart failed: {e}")

        def open_app(self, app):
            """Starts an app with gtk-launch, which knows its .desktop file."""
            command = ["gtk-launch", app.get_id()]
            if os.path.exists("/.flatpak-info"):
                display = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
                command = [
                    "flatpak-spawn",
                    "--host",
                    "--env=GDK_BACKEND=wayland",
                    f"--env=WAYLAND_DISPLAY={display}",
                ] + command
            try:
                self.run_cmd(shlex.join(command))
                self.recent_db.add_app(app.get_id())
            except Exception as e:
                self.logger.error(f"AppLauncher: Launch failed via gtk-launch: {e}")

        def on_filter(self, name, on):
            """A filter of the page with every app."""
            setattr(self, name, on)
            self.set_plugin_setting(["behavior", name], on)
            self.show_apps()

        # ---- Apps --------------------------------------------------------

        def ignored_ids(self):
            """The hidden apps."""
            return list(self.get_plugin_setting(["behavior", "ignored_apps"], []) or [])

        def pinned_ids(self):
            """The pinned apps; the ones of the dock until the user pins one."""
            pins = self.get_plugin_setting(["pinned"], None)
            if pins is None:
                limit = self.view_columns * ROWS_AT_HOME
                return first_pins(self.menu_handler.dock_items(), self.all_apps, limit)
            return [pin for pin in pins if pin in self.all_apps]

        @property
        def view_columns(self):
            return max(3, int(self.max_apps_per_row))

        def visible_apps(self):
            """The apps that are not hidden nor filtered out, by their id."""
            ignored = set() if self.show_ignored else set(self.ignored_ids())
            return {
                app_id: app
                for app_id, app in self.all_apps.items()
                if app_id not in ignored and (app.flatpak or not self.only_flatpak)
            }

        def show_apps(self):
            """Puts the apps on the page, or the search results while one is typed."""
            if self.view is None:
                return
            apps = self.visible_apps()
            pinned = [i for i in self.pinned_ids() if i in apps]
            self.view.show_apps(
                [apps[app_id] for app_id in pinned],
                recent_apps(
                    self.recent_db.fetch_recent(),
                    apps,
                    pinned,
                    self.view_columns * ROWS_AT_HOME,
                ),
                by_name(apps.values()),
            )
            if self.view.text:
                self.show_matches(self.view.text)

        def show_matches(self, text):
            times = self.recent_db.fetch_times()
            recent = sorted(times, key=times.get, reverse=True)
            found = search(text, self.visible_apps().values(), recent)
            self.view.show_results(found, times)

        # ---- Search ------------------------------------------------------

        def on_search(self, text):
            """The text changed: this computer at once, Flathub after a pause."""
            if self.search_timeout_id:
                self.glib.source_remove(self.search_timeout_id)
                self.search_timeout_id = None
            if not text:
                return
            self.show_matches(text)
            if len(text) >= STORE_MIN_LETTERS:
                self.search_timeout_id = self.glib.timeout_add(
                    SEARCH_DELAY_MS, self._ask_store, text
                )

        def _ask_store(self, text):
            self.search_timeout_id = None
            self.run_in_thread(self._search_store, text)
            return False

        def _search_store(self, text):
            """Thread: Flathub's answer."""
            hits = self.remote_apps.search(text)
            self.schedule_in_gtk_thread(self._show_store, text, hits)

        def _show_store(self, text, hits):
            if text == self.view.text:  # else the user typed on
                self.view.show_store(new_hits(hits, self.all_apps, STORE_SHOWN))

        # ---- Flathub's lists ----------------------------------------------

        def load_list(self, name):
            """Shows a list of Flathub: the saved one at once, then a newer one."""
            if name in self.lists:
                self._show_list(name, self.lists[name])
            asked = self.lists_read.get(name)
            fresh = asked is not None and self.time.monotonic() - asked < LIST_SECONDS
            if fresh or name in self.lists_loading:
                return
            self.lists_loading.add(name)
            self.run_in_thread(self._read_list, name)

        def _read_list(self, name):
            """Thread: the saved list, and Flathub's when that one is old."""
            hits, fresh = self.discover.saved(name)
            if hits:
                self.schedule_in_gtk_thread(self._show_list, name, hits)
            if not fresh:
                newer = self.discover.fetch(name)
                fresh = newer is not None
                if newer is not None or not hits:
                    self.schedule_in_gtk_thread(self._show_list, name, newer)
            self.schedule_in_gtk_thread(self._list_was_read, name, fresh)

        def _list_was_read(self, name, fresh):
            self.lists_loading.discard(name)
            if fresh:
                self.lists_read[name] = self.time.monotonic()

        def _show_list(self, name, hits):
            """Without the apps that are here already."""
            if hits is not None:
                self.lists[name] = hits
                hits = new_hits(hits, self.all_apps, PER_LIST)
            self.view.show_list(name, hits)
            if name == TRENDING and self.show_trending and hits is not None:
                self.view.show_shelf(hits)

        # ---- The popover -------------------------------------------------

        def ensure_popover_launcher(self):
            """Builds the popover the first time it is needed."""
            if self.popover_launcher is None:
                self.create_popover_launcher()
            return self.popover_launcher

        def open_popover_launcher(self, *_):
            """Toggles the visibility of the launcher popover."""
            popover = self.ensure_popover_launcher()
            if popover.is_visible():
                popover.popdown()
            else:
                popover.popup()

        def popover_is_open(self, popover, *_):
            """The popover was shown (it also says when it was hidden)."""
            if not popover.get_visible():
                return
            self.set_keyboard_on_demand(panel=self.panel_window)
            self.all_apps = self.scanner.scan()
            self.show_apps()
            if self.show_trending:
                self.load_list(TRENDING)
            self.view.start()

        def popover_is_closed(self, *_):
            """Handles UI logic when the popover closes."""
            # The panel keeps taking keys, as it was created. If it stopped here, the
            # next click would not give it the keyboard, and jff closes the popover
            # of a panel that takes keys while the keyboard is somewhere else.
            if self.panel_window is not None:
                self.panel_window.set_focus(None)
            if self.search_timeout_id:
                self.glib.source_remove(self.search_timeout_id)
                self.search_timeout_id = None

        def install_remote_app(self, hit: dict):
            """Opens the installer of a Flathub app."""
            self.menu_handler.pkg_helper.install_flatpak(hit)

    return AppLauncher
