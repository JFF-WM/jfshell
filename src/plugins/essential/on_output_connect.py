def get_plugin_metadata(_):
    about = (
        "Moves the panel to another monitor when its own one is turned off, and "
        "back when that one is on again."
    )
    return {
        "id": "org.jfshell.plugin.on_output_connect",
        "name": "Panel Output Mover",
        "version": "1.2.0",
        "enabled": True,
        "description": about,
    }


def get_plugin_class():
    from gi.repository import Gdk

    from src.core.create_panel import get_monitor_info, get_target_monitor
    from src.plugins.core._base import BasePlugin

    # A monitor is in the list a little before its name is known.
    MAX_TRIES = 10

    class PanelOutputMoverPlugin(BasePlugin):
        """Keeps the panel on its monitor whenever that one is connected."""

        def on_start(self):
            self.delay_ms = self.setting(["debounce_delay_ms"])
            self._update_id = 0
            self._tries = 0
            # Where the panel started, for a config that names no monitor
            self._home = self._name_of(self._configured())
            self._monitors = Gdk.Display.get_default().get_monitors()
            self._handler = self._monitors.connect(
                "items-changed", self._on_monitors_changed
            )

        def on_disable(self):
            self._monitors.disconnect(self._handler)
            if self._update_id:
                self.glib.source_remove(self._update_id)
                self._update_id = 0

        def _on_monitors_changed(self, *_):
            self._tries = 0
            self._schedule()

        def _schedule(self):
            """Moves the panel soon; a burst of changes moves it once."""
            if self._update_id:
                self.glib.source_remove(self._update_id)
            self._update_id = self.glib.timeout_add(self.delay_ms, self._update)

        def _update(self):
            self._update_id = 0
            if None in get_monitor_info() and self._tries < MAX_TRIES:
                self._tries += 1
                self._schedule()
                return False
            target = self._target()
            if target is not None:
                self._move_to(target["monitor"])
            return False

        def _configured(self):
            return get_target_monitor(
                self.config_handler.config_data, get_monitor_info()
            )

        def _target(self):
            """The monitor of the config, else the first home, else any."""
            target = self._configured()
            wanted = self.config_handler.get_root_setting(
                ["org.jfshell.panel", "primary_output", "name"], None
            )
            if self._name_of(target) != wanted:
                return get_monitor_info().get(self._home) or target
            return target

        @staticmethod
        def _name_of(monitor):
            return monitor["monitor"].get_connector() if monitor else None

        def _move_to(self, monitor):
            moved = False
            for panel in (self.top_panel, self.bottom_panel):
                if panel is None or self.layer_shell.get_monitor(panel) == monitor:
                    continue
                self.layer_shell.set_monitor(panel, monitor)
                moved = True
            if moved:
                self.logger.info(f"Panel moved to {monitor.get_connector()}")

    return PanelOutputMoverPlugin
