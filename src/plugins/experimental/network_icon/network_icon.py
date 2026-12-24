from src.shared.i18n import tr




def get_plugin_metadata(panel):
    id = "org.jfshell.plugin.network_icon"
    container, id = panel.config_handler.get_plugin_container("top-panel-systray", id)
    return {
        "id": id,
        "name": "Network Icon",
        "version": "1.0.0",
        "deps": ["calendar", "network_manager"],
        "index": 10,
        "container": container,
        "enabled": True,
        "description": (
            "Systray icon that opens the clock popover on the network (Wi-Fi) "
            "page added by the network_manager plugin. The icon and tooltip "
            "follow the current connection."
        ),
    }


def get_plugin_class():
    from gi.repository import Gtk
    from src.plugins.core._base import BasePlugin

    PAGE_ID = "network"

    class NetworkIconPlugin(BasePlugin):
        def on_start(self):
            """Create the systray button and follow the network_manager icon."""
            self.btn = Gtk.Button()
            self.btn.add_css_class("network-panel-button")
            self.btn.set_icon_name("network-wireless-symbolic")
            self.btn.set_tooltip_text(tr("Network"))
            self.btn.connect("clicked", self.on_clicked)
            self.add_cursor_effect(self.btn)
            self.main_widget = (self.btn, "append")
            network = self.plugins.get("network_manager")
            if network is not None and hasattr(network, "add_icon_listener"):
                network.add_icon_listener(self.apply)
            else:
                self.logger.error("Network Manager plugin is not loaded.")

        def apply(self, icon: str, tooltip: str) -> None:
            """Set icon and tooltip from the network_manager state (GTK thread)."""
            self.btn.set_icon_name(icon)
            self.btn.set_tooltip_text(tooltip)

        def on_clicked(self, *_):
            """Open the clock popover on the network page, or close it when the
            network page is already showing."""
            if "calendar" not in self.plugins:
                self.logger.error("Calendar plugin is not loaded.")
                return
            self.plugins["calendar"].open_page(PAGE_ID)

        def on_disable(self) -> None:
            """Stop following the network_manager icon."""
            network = self.plugins.get("network_manager")
            if network is not None and hasattr(network, "remove_icon_listener"):
                network.remove_icon_listener(self.apply)

    return NetworkIconPlugin
