"""The keyboard of a layer window that is typed in as soon as it opens."""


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
