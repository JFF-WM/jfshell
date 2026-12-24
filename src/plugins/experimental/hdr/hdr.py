from src.shared.i18n import tr




def get_plugin_metadata(_):
    about = (
        "Adds an HDR page to the clock popover: turn HDR on or off per monitor, "
        "pick a ready-made mode or your own, and fine tune brightness, contrast, "
        "shadows and color while jff runs."
    )

    return {
        "id": "org.jfshell.plugin.hdr",
        "name": "HDR",
        "version": "2.0.0",
        "enabled": True,
        "priority": 98,
        "deps": ["calendar", "css_generator"],
        "description": about,
    }


def get_plugin_class():
    import threading

    from src.core.compositor.ipc import jff_msg
    from src.plugins.core._base import BasePlugin
    from ._client import HdrClient
    from ._looks import MINE, MODES, changes, from_old_settings, look_of, updated
    from ._page import HdrPage

    PAGE_ID = "hdr"
    MONITORS_KEY = ["monitors"]
    RESTORE_KEY = ["restore_on_start"]
    OLD_SETTINGS_KEY = ["settings"]

    class HdrPlugin(BasePlugin):
        """Plugin that adds an HDR control page to the calendar popover's sidebar."""

        def __init__(self, panel_instance):
            super().__init__(panel_instance)

        def on_start(self):
            """Read the settings, build the page and add it to the popover."""
            self.selected = ""
            self.states = {}
            self.refresh_id = 0
            # Raised by every change: an answer read before it is old
            self.epoch = 0
            self.page = None
            self.calendar = None
            # Commands go to jff one at a time and in order
            self.lock = threading.Lock()
            self.client = HdrClient(jff_msg)

            icon = self.setting(["icon"])
            peak_max = min(max(int(self.setting(["peak_max"])), 100), 10000)
            self.refresh_seconds = max(int(self.setting(["refresh_seconds"])), 1)
            self.restore_on_start = bool(self.get_plugin_setting(RESTORE_KEY, True))
            # Name of a monitor -> its "enabled", "look" and "mine"
            self.saved = dict(self.get_plugin_setting(MONITORS_KEY, {}) or {})
            # Older versions kept one set of settings for every monitor
            self.old_mine = from_old_settings(
                self.get_plugin_setting(OLD_SETTINGS_KEY, {})
            )

            if "calendar" not in self.plugins:
                self.logger.error("Calendar plugin is not loaded. Cannot add HDR page.")
                return

            self.calendar = self.plugins["calendar"]
            self.page = HdrPage(
                self.on_action,
                self.gtk_helper.add_cursor_effect,
                peak_max,
                self.restore_on_start,
            )
            self.calendar.add_page(
                PAGE_ID,
                [
                    icon,
                    "preferences-desktop-display-symbolic",
                    "video-display-symbolic",
                ],
                "HDR",
                self.page,
                on_show=self.on_page_show,
                on_hide=self.on_page_hide,
            )
            self.plugins["css_generator"].install_css("hdr.css")
            if self.restore_on_start and self.saved:
                self.run_in_thread(self.restore)

        def on_disable(self):
            self.stop_polling()
            if self.page:
                self.page.cancel_timers()
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)

        # ---- Reading -----------------------------------------------------

        def on_page_show(self):
            self.refresh()
            self.stop_polling()
            self.refresh_id = self.glib.timeout_add_seconds(
                self.refresh_seconds, self.on_tick
            )

        def on_page_hide(self):
            self.stop_polling()
            self.page.close_tuning()

        def stop_polling(self):
            if self.refresh_id:
                self.glib.source_remove(self.refresh_id)
                self.refresh_id = 0

        def on_tick(self):
            self.refresh()
            return True

        def refresh(self):
            self.run_in_thread(self.read, self.epoch)

        def read(self, epoch, changed="", error=""):
            """Thread: the state of every monitor. ``changed`` is the one the user
            has just changed, so its settings are kept."""
            try:
                states = self.client.states()
                if not states:
                    raise RuntimeError("jff reports no monitors")
            except Exception as e:
                self.schedule_in_gtk_thread(self.show_failure, epoch, str(e))
                return
            self.schedule_in_gtk_thread(self.show, epoch, states, changed, error)

        def show_failure(self, epoch, error):
            if epoch == self.epoch:
                self.page.show_unavailable(error)

        def show(self, epoch, states, changed, error):
            """GTK thread: the page follows what jff really has."""
            if epoch != self.epoch or self.page.is_moving:
                return
            self.states = {state.name: state for state in states}
            if self.selected not in self.states:
                on = [state.name for state in states if state.requested]
                self.selected = (on or list(self.states))[0]
            if changed in self.states and not error:
                self.save(changed)
            self.page.show_states(states, self.selected, self.mine_of(self.selected))
            if error:
                self.page.show_message(error, bad=True)

        # ---- Keeping -----------------------------------------------------

        def mine_of(self, name):
            return self.saved.get(name, {}).get(MINE) or self.old_mine

        def save(self, name):
            entry = updated({MINE: self.mine_of(name)}, self.states[name])
            if entry == self.saved.get(name):
                return
            self.saved[name] = entry
            try:
                self.set_plugin_setting(MONITORS_KEY, self.saved)
            except Exception as e:
                self.logger.error(f"Failed to save HDR settings: {e}")

        def restore(self):
            """Thread: gives each monitor what was kept for it. Nothing is sent for
            what jff already has, as after a restart of the panel alone."""
            with self.lock:
                try:
                    states = self.client.states()
                except Exception as e:
                    self.logger.error(f"HDR settings not restored: {e}")
                    return
                for state in states:
                    entry = self.saved.get(state.name)
                    if not entry:
                        continue
                    for key, value in changes(look_of(state), entry.get("look", {})):
                        self.try_to(self.client.set, state.name, key, value)
                    enabled = entry.get("enabled")
                    if isinstance(enabled, bool) and enabled != state.requested:
                        self.try_to(self.client.set_enabled, state.name, enabled)

        def try_to(self, command, *args):
            try:
                command(*args)
            except Exception as e:
                self.logger.error(f"HDR settings of {args[0]} not restored: {e}")

        # ---- Changing ----------------------------------------------------

        def on_action(self, action, monitor, value):
            """GTK thread: what the user does on the page."""
            if action == "restore":
                self.restore_on_start = value
                self.set_plugin_setting(RESTORE_KEY, value)
            elif action == "copy":
                self.copy(self.states.get(monitor))
            elif action == "select":
                self.selected = monitor
                self.epoch += 1
                self.refresh()
            elif action == "enable":
                self.selected = monitor
                self.run_command(monitor, self.client.set_enabled, monitor, value)
            elif action == "set":
                self.run_command(monitor, self.client.set, monitor, *value)
            elif action == "reset":
                self.run_command(monitor, self.client.reset, monitor)
            elif action == "mode":
                self.choose_mode(monitor, value)

        def choose_mode(self, monitor, key):
            look = next((mode.look for mode in MODES if mode.key == key), None)
            if look is None:
                look = self.mine_of(monitor)
                if not look:
                    self.page.open_tuning()  # there is none yet: make it there
                    return
            wanted = changes(look_of(self.states[monitor]), look)
            self.run_command(monitor, self.apply, monitor, wanted)

        def apply(self, monitor, wanted):
            for key, value in wanted:
                self.client.set(monitor, key, value)

        def run_command(self, monitor, command, *args):
            self.epoch += 1
            self.run_in_thread(self.execute, self.epoch, monitor, command, args)

        def execute(self, epoch, monitor, command, args):
            """Thread: one change, then the state it left behind."""
            error = ""
            with self.lock:
                try:
                    command(*args)
                except Exception as e:
                    error = str(e)
            self.read(epoch, monitor, error)

        def copy(self, state):
            if state is None or not state.kdl:
                self.page.show_note(tr("Nothing differs from the config file."))
                return
            display = self.gdk.Display.get_default()
            display.get_clipboard().set(state.kdl)
            self.page.show_note(
                tr(
                    'Copied. Paste it in output "{name}" of the jff config file.',
                    name=state.name,
                )
            )

    return HdrPlugin
