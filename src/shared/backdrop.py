"""Full screen click catcher behind a centered layer-shell dialog."""


def create_backdrop(layer_shell, namespace, css_class, on_click):
    """A hidden window covering the monitor that calls ``on_click`` when clicked.

    The dialog has to be on the overlay layer to stay above it. ``css_class``
    must give it a background that is not fully transparent: GTK never draws an
    empty window, and a surface with nothing drawn gets no clicks.
    """
    from gi.repository import Gtk

    window = Gtk.Window()
    window.add_css_class(css_class)
    window.remove_css_class("background")
    layer_shell.init_for_window(window)
    layer_shell.set_namespace(window, namespace)
    layer_shell.set_layer(window, layer_shell.Layer.TOP)
    for edge in ("TOP", "BOTTOM", "LEFT", "RIGHT"):
        layer_shell.set_anchor(window, getattr(layer_shell.Edge, edge), True)
    # Covers the panels too.
    layer_shell.set_exclusive_zone(window, -1)
    window.set_child(Gtk.Box(hexpand=True, vexpand=True))
    click = Gtk.GestureClick(button=0)
    click.connect("released", lambda *_: on_click())
    window.add_controller(click)
    return window
