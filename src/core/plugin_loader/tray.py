"""The icons in the tray area of the panel, and which of them the user hid."""

from typing import Any, Dict, Set

from gi.repository import Gtk  # pyright: ignore

SETTING = "hide_in_systray"
TRAY_BOXES = (
    "top_panel_box_systray",
    "top_panel_box_for_buttons",
    "bottom_panel_box_systray",
    "bottom_panel_box_for_buttons",
    "single_panel_box_systray",
    "single_panel_box_buttons",
)


class TrayIcons:
    """Each plugin of the tray sits in a slot, and hiding the icon hides the slot.

    A plugin shows and hides its own widget (the battery, the updates), so its
    widget can't also carry what the user chose.
    """

    def __init__(self, panel: Any) -> None:
        self.panel = panel
        self.slots: Dict[str, Gtk.Box] = {}
        self.hidden: Set[str] = set()
        self.needed: Set[str] = set()

    def holds(self, target: Any) -> bool:
        """Whether a box of the panel is part of the tray area."""
        return target is not None and any(
            getattr(self.panel, name, None) is target for name in TRAY_BOXES
        )

    def add(self, plugin_id: str, widget: Gtk.Widget) -> Gtk.Box:
        """Puts the widget of a plugin in a slot, which goes in the panel."""
        slot = Gtk.Box()
        slot.append(widget)
        self.slots[plugin_id] = slot
        if self.panel.config_handler.get_root_setting([plugin_id, SETTING]):
            self.hidden.add(plugin_id)
        else:
            self.hidden.discard(plugin_id)
        self._update(plugin_id)
        return slot

    def _update(self, plugin_id: str) -> None:
        if plugin_id in self.slots:
            self.slots[plugin_id].set_visible(
                plugin_id not in self.hidden or plugin_id in self.needed
            )

    def is_shown(self, plugin_id: str) -> bool:
        """What the user chose."""
        return plugin_id not in self.hidden

    def set_needed(self, plugin_id: str, needed: bool) -> None:
        """Keeps a hidden icon in the tray for as long as it has to be there, such
        as the one that stops a recording."""
        if needed:
            self.needed.add(plugin_id)
        else:
            self.needed.discard(plugin_id)
        self._update(plugin_id)

    def is_waiting(self, plugin_id: str) -> bool:
        """Whether the plugin itself has nothing to show now."""
        flow = self.slots[plugin_id].get_first_child()
        child = flow.get_first_child() if flow is not None else None
        widget = child.get_first_child() if child is not None else None
        return widget is not None and not (
            flow.get_visible() and child.get_visible() and widget.get_visible()
        )

    def set_shown(self, plugin_id: str, shown: bool) -> None:
        """Shows or hides an icon now, and for the next start."""
        if shown:
            self.hidden.discard(plugin_id)
        else:
            self.hidden.add(plugin_id)
        self._update(plugin_id)
        self.panel.config_handler.set_root_setting([plugin_id, SETTING], not shown)
