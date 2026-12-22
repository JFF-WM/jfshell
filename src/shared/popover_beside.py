"""Opens a popover beside another widget than its own, for that one time."""

from gi.repository import GLib, Gtk  # pyright: ignore


def popup_beside(popover: Gtk.Popover, widget: Gtk.Widget) -> None:
    """Opens ``popover`` at ``widget`` and gives it back to its parent once closed."""
    home = popover.get_parent()
    if home is None or home is widget:
        popover.popup()
        return
    popover.unparent()
    popover.set_parent(widget)
    handler = 0

    def go_home() -> bool:
        # It may have been opened again, or moved, in the meantime.
        if popover.get_parent() is widget and not popover.get_visible():
            popover.disconnect(handler)
            popover.unparent()
            popover.set_parent(home)
        return False

    handler = popover.connect("closed", lambda *_: GLib.idle_add(go_home))
    popover.popup()
