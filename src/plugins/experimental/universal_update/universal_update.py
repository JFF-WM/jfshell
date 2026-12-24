from src.shared.i18n import tr




def get_plugin_metadata(panel):
    """Retrieves the metadata for the Universal Update plugin.

    Args:
        panel: The panel instance, used to resolve the systray container.

    Returns:
        dict: A dictionary containing plugin identification, requirements, and metadata.
    """
    import shutil

    bins = ["pacman", "dnf", "apt", "zypper", "xbps-install", "apk", "flatpak"]
    ENABLE = any(shutil.which(b) for b in bins)
    id = "org.jfshell.plugin.universal_update"
    container, id = panel.config_handler.get_plugin_container("top-panel-systray", id)
    return {
        "id": id,
        "name": "Universal Update",
        "version": "3.0.0",
        "enabled": ENABLE,
        "container": container,
        "index": 12,
        "deps": ["css_generator", "calendar"],
        "description": "Universal Linux update manager with per-backend custom commands, shown as a page of the clock popover. A systray icon appears while updates are available and opens that page.",
    }


def get_plugin_class():
    """Returns the UniversalUpdate plugin class definition with logic for background updates.

    Returns:
        type: The UniversalUpdate class inheriting from BasePlugin.
    """
    import shutil
    from datetime import datetime
    from src.plugins.core._base import BasePlugin
    from ._history import read_history
    from ._manager import get_manager
    from ._page import UpdatesPage

    PAGE_ID = "universal_update"

    class UniversalUpdate(BasePlugin):
        """Plugin for orchestrating system updates across multiple Linux package managers."""

        def __init__(self, panel_instance):
            """Initializes the UniversalUpdate plugin, registering settings and UI components.

            Args:
                panel_instance: The main panel instance this plugin is attached to.
            """
            super().__init__(panel_instance)

        def delay_on_start(self):
            """Initializes the UI popover and starts the periodic update checking loop."""
            custom_cmds = {
                "pacman": self.setting(["commands", "pacman"]),
                "dnf": self.setting(["commands", "dnf"]),
                "apt": self.setting(["commands", "apt"]),
                "zypper": self.setting(["commands", "zypper"]),
                "xbps": self.setting(["commands", "xbps"]),
                "apk": self.setting(["commands", "apk"]),
                "flatpak": self.setting(["commands", "flatpak"]),
            }
            UpdateManager = get_manager()
            self.manager = UpdateManager(
                config={k: v for k, v in custom_cmds.items() if v}
            )
            self.check_interval_seconds = self.setting(["timing", "check_interval_seconds"])
            self.check_timeout_seconds = self.setting(["timing", "check_timeout_seconds"])
            self.terminal_monitor_interval_seconds = self.setting(["timing", "terminal_monitor_interval_seconds"])

            self.update_command = self.setting(["actions", "system_update_command"], self.manager.get_combined_command())

            self.terminal_preference = self.setting(["actions", "terminal_preference"])
            self.list_max_height = self.setting(["ui", "list_max_height"])
            self.main_icon = self.setting(["main_icon"])
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add Universal Update page."
                )
                return False
            self.calendar = self.plugins["calendar"]
            self.is_checking = False
            self.terminal_pid = None
            # Result of the last good check of each package manager
            self.known_updates = {}
            self.last_good_check = None
            self._setup_popover()
            self.run_in_async_task(self._manual_refresh())
            self.glib.timeout_add_seconds(
                self.check_interval_seconds, self._check_updates_periodically
            )
            self.plugins["css_generator"].install_css("universal-update.css")
            return False

        def on_start(self):
            self.calendar = None
            self.trigger_button = None
            # Systray icon, shown only while updates are pending. The panel
            # loader places main_widget in the configured container.
            self.systray_button = self.gtk.Button()
            self.systray_button.set_icon_name("software-update-available-symbolic")
            self.systray_button.add_css_class("flat")
            self.systray_button.add_css_class("panel-menu-button")
            self.systray_button.add_css_class("universal-update-panel-button")
            self.systray_button.connect("clicked", self._on_systray_clicked)
            self.add_cursor_effect(self.systray_button)
            self._set_systray_visible(False)
            self.main_widget = (self.systray_button, "append")
            self.glib.timeout_add_seconds(10, self.delay_on_start)

        def _set_systray_visible(self, visible: bool) -> None:
            """Show or hide the systray icon, including its flow box wrapper."""
            self.systray_button.set_visible(visible)
            parent = self.systray_button.get_parent()
            if isinstance(parent, self.gtk.FlowBoxChild):
                parent.set_visible(visible)

        def _on_systray_clicked(self, *_) -> None:
            """Open the clock popover on the updates page, or close it when
            that page is already showing."""
            if self.calendar:
                self.calendar.open_page(PAGE_ID)

        def _setup_popover(self):
            """Adds the page to the clock popover."""
            self.page = UpdatesPage(
                on_refresh=lambda: self.run_in_async_task(self._manual_refresh()),
                on_update=self._launch_terminal,
                add_cursor=self.gtk_helper.add_cursor_effect,
                list_height=int(self.list_max_height),
            )
            added = self.calendar.add_page(
                PAGE_ID,
                [self.main_icon, "software-update-available-symbolic"],
                tr("Updates"),
                self.page,
                on_show=self._on_page_show,
                on_hide=self.page.close_history,
            )
            if added:
                self.trigger_button = self.calendar.pages[PAGE_ID]["button"]
                self.trigger_button.add_css_class("universal-update-button")

        def _on_page_show(self):
            """Triggers a refresh of the update count when the page becomes visible."""
            self.run_in_async_task(self._manual_refresh())

        def on_disable(self):
            """Takes the page out of the clock popover and hides the systray icon."""
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)
            self.trigger_button = None
            self._set_systray_visible(False)

        async def _manual_refresh(self):
            """Performs an asynchronous update check, preventing concurrent polling operations."""
            if self.is_checking:
                return
            self.is_checking = True
            self.schedule_in_gtk_thread(self.page.set_checking, True)
            try:
                await self._check_updates()
            except Exception as e:
                self.logger.exception(f"Update check failed: {e}")
            finally:
                self.is_checking = False
                self.schedule_in_gtk_thread(self.page.set_checking, False)

        def _check_updates_periodically(self):
            """Periodic callback for GLib timeout to trigger background update checks.

            Returns:
                bool: True to keep the timeout active.
            """
            if not self.is_checking:
                self.run_in_async_task(self._manual_refresh())
            return True

        async def _check_updates(self):
            """Queries the update backends and the update log, then shows both."""
            log = self.manager.history_log()
            if log:
                history = await self.asyncio.to_thread(read_history, log)
                self.schedule_in_gtk_thread(self.page.set_history, history)
            tools = (self.asyncio, self.subprocess, self.check_timeout_seconds)
            details = await self.manager.check_all_details(*tools)
            failed = [name for name, updates in details if updates is None]
            for name, updates in details:
                if updates is not None:
                    self.known_updates[name] = updates
            if len(failed) < len(details) or not details:
                self.last_good_check = datetime.now()
            shown = [(name, self.known_updates.get(name, [])) for name, _ in details]
            size = None
            if not failed and any(updates for _, updates in shown):
                size = await self.manager.download_size(*tools)
            self.schedule_in_gtk_thread(self._update_ui, shown, failed, size)

        def _update_ui(self, details, failed, size):
            """Shows the result of a check on the page and in the systray."""
            if self.trigger_button is None:
                return
            title = self.page.show_updates(details, self.last_good_check, failed, size)
            self._set_systray_visible(any(updates for _, updates in details))
            self.systray_button.set_tooltip_text(title)

        def _launch_terminal(self):
            """Spawns the preferred terminal to execute the combined update command string."""
            terminal = next(
                (t for t in self.terminal_preference if shutil.which(t)), None
            )
            if not terminal:
                self.page.set_note(tr("No terminal found. Choose one in the settings."))
                return
            wrapped_command = f"sh -c \"{self.update_command}; echo; echo 'Task finished. Press Enter to exit...'; read\""
            cmd = [terminal, "-e", "sh", "-c", wrapped_command]
            try:
                proc = self.subprocess.Popen(cmd)
                self.terminal_pid = proc.pid
                self.glib.timeout_add_seconds(
                    self.terminal_monitor_interval_seconds, self._monitor_terminal
                )
            except Exception as e:
                self.logger.exception(f"Launch error: {e}")
            self.calendar.popover_calendar.popdown()

        def _monitor_terminal(self):
            """Monitors the terminal process PID and refreshes status once the process exits.

            Returns:
                bool: True if monitoring should continue, False if process finished.
            """
            if not self.terminal_pid:
                return False
            try:
                res = self.subprocess.run(
                    ["ps", "-p", str(self.terminal_pid)], capture_output=True
                )
                if res.returncode != 0:
                    self.terminal_pid = None
                    self.run_in_async_task(self._manual_refresh())
                    return False
                return True
            except Exception:
                return False

    return UniversalUpdate
