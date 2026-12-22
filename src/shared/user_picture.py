"""The picture of the user.

It is the first of these that is an image: ``~/.face``, ``~/.face.icon``, and the
picture set in the settings of GNOME or KDE, which AccountsService keeps.
"""

import logging
import os
from pathlib import Path
from typing import Any, Callable, List, Optional

from gi.repository import Gdk, GdkPixbuf, Gio, GLib  # pyright: ignore

logger = logging.getLogger(__name__)

HOME_FILES = (".face", ".face.icon")
SERVICE = "org.freedesktop.Accounts"
SERVICE_PATH = "/org/freedesktop/Accounts"
TIMEOUT_MS = 3000


def home_pictures(home: Path) -> List[Path]:
    """The picture files that are in the home folder, the preferred one first."""
    return [home / name for name in HOME_FILES if (home / name).is_file()]


def load(path: Path, side: int) -> Optional[Any]:
    """The middle of an image as a square of up to ``side`` pixels, or None when
    the file can't be read as an image.

    It is made small here, to the pixels it gets on the screen. GTK would shrink the
    whole photo while it draws, which leaves it blurred at the size of an avatar.
    """
    try:
        image = GdkPixbuf.Pixbuf.new_from_file(str(path))
    except GLib.Error as e:
        logger.warning(f"User picture: could not load {path}: {e.message}")
        return None
    image = image.apply_embedded_orientation() or image
    width, height = image.get_width(), image.get_height()
    square = min(width, height)
    left, top = (width - square) // 2, (height - square) // 2
    image = image.new_subpixbuf(left, top, square, square)
    if square > side:
        image = image.scale_simple(side, side, GdkPixbuf.InterpType.BILINEAR)
    return Gdk.Texture.new_for_pixbuf(image)


def show_on(avatar: Any, home: Optional[Path] = None) -> None:
    """Puts the picture of the user on an Adw.Avatar.

    Without one the avatar keeps the initials. AccountsService answers later, so
    nothing waits for it.
    """
    shown: List[Path] = []

    def show(path: Path) -> bool:
        texture = load(path, avatar.get_size() * avatar.get_scale_factor())
        if texture is None:
            return False
        shown[:] = [path]
        avatar.set_custom_image(texture)
        return True

    # Known once the avatar is on a monitor, and another one may differ.
    avatar.connect("notify::scale-factor", lambda *_: shown and show(shown[0]))

    if any(show(path) for path in home_pictures(home or Path.home())):
        return
    ask_accounts_service(
        lambda icon: icon and Path(icon).is_file() and show(Path(icon))
    )


def ask_accounts_service(found: Callable[[str], Any]) -> None:
    """Calls ``found`` with the picture file AccountsService has, if it has one."""

    def call(bus, path, interface, method, args, done):
        def answered(bus, result):
            try:
                done(bus, bus.call_finish(result).unpack()[0])
            except GLib.Error as e:
                logger.debug(f"User picture: AccountsService: {e.message}")

        bus.call(
            SERVICE,
            path,
            interface,
            method,
            args,
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            answered,
        )

    def connected(_source, result):
        try:
            bus = Gio.bus_get_finish(result)
        except GLib.Error as e:
            logger.debug(f"User picture: no system bus: {e.message}")
            return
        uid = GLib.Variant("(x)", (os.getuid(),))
        call(bus, SERVICE_PATH, SERVICE, "FindUserById", uid, user_found)

    def user_found(bus, user_path):
        what = GLib.Variant("(ss)", (f"{SERVICE}.User", "IconFile"))
        properties = "org.freedesktop.DBus.Properties"
        call(bus, user_path, properties, "Get", what, lambda _bus, icon: found(icon))

    Gio.bus_get(Gio.BusType.SYSTEM, None, connected)
