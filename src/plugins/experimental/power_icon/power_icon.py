def get_plugin_metadata(panel):
    id = "org.jfshell.plugin.power_icon"
    container, id = panel.config_handler.get_plugin_container("top-panel-systray", id)
    return {
        "id": id,
        "name": "Battery Icon",
        "version": "1.0.0",
        "deps": ["calendar", "power"],
        "index": 12,
        "container": container,
        "enabled": True,
        "description": (
            "Laptop battery indicator that opens the clock popover on the Power "
            "page added by the power plugin. It stays hidden on machines "
            "without a battery."
        ),
    }


def get_plugin_class():
    from gi.repository import Gtk
    from src.plugins.core._base import BasePlugin
    from src.plugins.experimental.power._power_model import (
        icon_candidates,
        state_text,
    )

    PAGE_ID = "power"

    class PowerIconPlugin(BasePlugin):
        def on_start(self):
            """Create the systray button and follow the power plugin."""
            self.show_percentage = bool(
                self.get_plugin_setting_add_hint(
                    ["show_percentage"],
                    True,
                    "Show the battery percentage next to the icon.",
                )
            )
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            self.image = Gtk.Image.new_from_icon_name("battery-symbolic")
            self.label = Gtk.Label()
            self.label.set_visible(False)
            box.append(self.image)
            box.append(self.label)
            self.btn = Gtk.Button()
            self.btn.set_child(box)
            self.btn.add_css_class("power-panel-button")
            self.btn.set_visible(False)
            self.btn.connect("clicked", self.on_clicked)
            self.add_cursor_effect(self.btn)
            self.main_widget = (self.btn, "append")
            power = self.plugins.get("power")
            if power is not None and hasattr(power, "add_listener"):
                power.add_listener(self.apply)
            else:
                self.logger.error("Power plugin is not loaded.")

        def apply(self, summary) -> None:
            """Set icon, percentage and tooltip (GTK thread)."""
            self.set_shown(summary is not None)
            if summary is None:
                return
            self.image.set_from_icon_name(
                self.plugins["calendar"].resolve_icon(icon_candidates(summary))
            )
            self.label.set_label(f"{summary.percent}%")
            self.label.set_visible(self.show_percentage)
            self.btn.set_tooltip_text(f"{summary.percent}% · {state_text(summary)}")

        def set_shown(self, shown: bool) -> None:
            """Also hide the panel's wrappers, so no empty slot stays in the systray."""
            self.btn.set_visible(shown)
            child = self.btn.get_parent()
            if isinstance(child, Gtk.FlowBoxChild):
                child.set_visible(shown)
                flow = child.get_parent()
                if flow is not None and flow.has_css_class("box-widgets"):
                    flow.set_visible(shown)

        def on_clicked(self, *_):
            """Open the clock popover on the Power page, or close it when the
            Power page is already showing."""
            if "calendar" not in self.plugins:
                self.logger.error("Calendar plugin is not loaded.")
                return
            self.plugins["calendar"].open_page(PAGE_ID)

        def on_disable(self) -> None:
            """Stop following the power plugin."""
            power = self.plugins.get("power")
            if power is not None and hasattr(power, "remove_listener"):
                power.remove_listener(self.apply)

    return PowerIconPlugin
