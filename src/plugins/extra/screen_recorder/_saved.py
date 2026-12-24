"""The "recording saved" notification, and opening the folder when it is clicked.

Two ways to the folder, because notification clients differ: the ``url`` hint,
which jfshell's own server opens on a click, and the standard ``default`` action,
which other servers report back with the ``ActionInvoked`` signal.
"""

import os
import subprocess
import threading
from typing import Any, Callable, Dict, List, Sequence

from src.shared.i18n import tr



SERVICE = "org.freedesktop.Notifications"
OBJECT = "/org/freedesktop/Notifications"
DEFAULT_ACTION = "default"
TITLE = tr("Recording saved")
ICON = "media-record"
TIMEOUT_MS = 10000


def folder_of(files: Sequence[str]) -> str:
    """The folder holding the first recorded file, as a plain path.

    A path, not a ``file://`` URI: not every file manager decodes the escapes a
    URI has for letters like the one in ``Vídeos``.
    """
    return os.path.dirname(os.path.abspath(files[0]))


def open_folder(folder: str, spawn: Callable[..., Any] = subprocess.Popen) -> None:
    """Hand a folder to ``xdg-open``, without waiting for it.

    Raises:
        OSError: ``xdg-open`` could not run.
    """
    process = spawn(["xdg-open", folder], start_new_session=True)
    threading.Thread(target=process.wait, daemon=True).start()


def body(files: Sequence[str]) -> str:
    """Where the recording is, and what a click does."""
    return "\n".join(files) + tr("\nClick to open the folder.")


class SavedNotifier:
    """Sends the notification and opens the folder when its action is invoked."""

    def __init__(self, logger: Any) -> None:
        self.logger = logger
        self.folders: Dict[int, str] = {}
        self.bus: Any = None
        self.subscriptions: List[int] = []

    def connect(self) -> None:
        """Get the session bus and listen for clicks, once."""
        if self.bus is not None:
            return
        from gi.repository import Gio

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        for signal, handler in (
            ("ActionInvoked", self.on_action),
            ("NotificationClosed", self.on_closed),
        ):
            self.subscriptions.append(
                bus.signal_subscribe(
                    None,
                    SERVICE,
                    signal,
                    OBJECT,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    handler,
                )
            )
        self.bus = bus

    def send(self, files: Sequence[str]) -> None:
        """Tell the user where the recording went (GTK thread).

        Args:
            files: The recorded files, at least one.
        """
        from gi.repository import Gio, GLib

        self.connect()
        folder = folder_of(files)
        arguments = GLib.Variant(
            "(susssasa{sv}i)",
            (
                "JFShell",
                0,
                ICON,
                TITLE,
                body(files),
                [DEFAULT_ACTION, tr("Open folder")],
                {"url": GLib.Variant("s", folder)},
                TIMEOUT_MS,
            ),
        )
        self.bus.call(
            SERVICE,
            OBJECT,
            SERVICE,
            "Notify",
            arguments,
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            self.on_sent,
            folder,
        )

    def on_sent(self, bus: Any, result: Any, folder: str) -> None:
        """Remember which folder belongs to the id the server gave."""
        try:
            (identifier,) = bus.call_finish(result).unpack()
        except Exception as err:
            self.logger.error(f"Screen recorder: notification not sent: {err}")
            return
        self.folders[identifier] = folder
        self.logger.info(
            f"Screen recorder: notification {identifier} sent for {folder}"
        )

    def on_action(self, _bus, _sender, _path, _interface, _signal, parameters) -> None:
        """Open the folder when one of our notifications is clicked."""
        identifier, action = parameters.unpack()
        folder = (
            self.folders.pop(identifier, None) if action == DEFAULT_ACTION else None
        )
        if folder is None:
            return
        try:
            open_folder(folder)
        except OSError as err:
            self.logger.error(f"Screen recorder: can't open {folder}: {err}")

    def on_closed(self, _bus, _sender, _path, _interface, _signal, parameters) -> None:
        """Forget a notification that is gone."""
        self.folders.pop(parameters.unpack()[0], None)

    def close(self) -> None:
        """Stop listening."""
        for subscription in self.subscriptions:
            self.bus.signal_unsubscribe(subscription)
        self.subscriptions = []
        self.bus = None
        self.folders.clear()
