"""The keyboard of a layer window that is typed in as soon as it opens."""

from gi.repository import GLib  # pyright: ignore


def take_keyboard(layer_shell, window) -> None:
    """Gives ``window`` the keyboard when it opens, and lets others have it after.

    Only a window that asks for every key gets the keyboard without a click. Kept that
    way, nothing else could be typed in while it is open, so it only asks to open.
    """
    mode = layer_shell.KeyboardMode

    def on_active(*_):
        if window.is_active():
            layer_shell.set_keyboard_mode(window, mode.ON_DEMAND)

    layer_shell.set_keyboard_mode(window, mode.EXCLUSIVE)
    window.connect("notify::is-active", on_active)
    window.connect(
        "unmap", lambda *_: layer_shell.set_keyboard_mode(window, mode.EXCLUSIVE)
    )


def with_keyboard(layer_shell, window, then, patience_ms=400) -> None:
    """Calls ``then()`` once the panel ``window`` has the keyboard, or at the latest
    after ``patience_ms``.

    jff closes a popover of a panel that does not have it, which is so for one that
    opens because of a click in another window.
    """
    if window.is_active():
        then()
        return
    mode = layer_shell.KeyboardMode
    waiting = []

    def go(late):
        handler, source = waiting
        window.disconnect(handler)
        if not late:
            GLib.source_remove(source)
        # It keeps the keyboard until something else is clicked.
        layer_shell.set_keyboard_mode(window, mode.ON_DEMAND)
        then()
        return GLib.SOURCE_REMOVE

    waiting += [
        window.connect("notify::is-active", lambda *_: go(False)),
        GLib.timeout_add(patience_ms, go, True),
    ]
    layer_shell.set_keyboard_mode(window, mode.EXCLUSIVE)
