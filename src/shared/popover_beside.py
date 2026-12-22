"""Opens a popover beside another widget than its own, for that one time."""

from gi.repository import Gdk, Gtk  # pyright: ignore


def popup_beside(popover: Gtk.Popover, widget: Gtk.Widget) -> None:
    """Opens ``popover`` at ``widget``, a widget of the same window.

    It keeps its parent and only points elsewhere: below another widget it would take
    the styles meant for what is in there.
    """
    home = popover.get_parent()
    found, bounds = widget.compute_bounds(home) if home is not None else (False, None)
    if not found:
        popover.popup()
        return
    spot = Gdk.Rectangle()
    spot.x, spot.y = round(bounds.get_x()), round(bounds.get_y())
    spot.width, spot.height = round(bounds.get_width()), round(bounds.get_height())
    popover.set_pointing_to(spot)
    handler = 0

    def closed(*_args) -> None:
        popover.disconnect(handler)
        popover.set_pointing_to(None)

    handler = popover.connect("closed", closed)
    popover.popup()
