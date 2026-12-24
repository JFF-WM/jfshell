"""Notifications of notes, with buttons that report back."""

from typing import Any, Callable, Dict, List, Sequence, Tuple

from gi.repository import Gio, GLib  # pyright: ignore

from src.shared.i18n import tr



SERVICE = "org.freedesktop.Notifications"
OBJECT = "/org/freedesktop/Notifications"
ICON = "alarm-symbolic"
# Until it is answered
STAYS = 0


class NoteAlerts:
    """``on_action(note_id, key)`` is called for a click, in the GTK thread."""

    def __init__(self, on_action: Callable[[int, str], None], logger: Any):
        self._on_action = on_action
        self._logger = logger
        self._bus: Any = None
        self._subscriptions: List[int] = []
        self._notes: Dict[int, int] = {}

    def _connect(self):
        if self._bus is not None:
            return
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._subscriptions.append(
            self._bus.signal_subscribe(
                None,
                SERVICE,
                "ActionInvoked",
                OBJECT,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_invoked,
            )
        )

    def close(self):
        for subscription in self._subscriptions:
            self._bus.signal_unsubscribe(subscription)
        self._subscriptions = []
        self._bus = None

    def send(
        self,
        note_id: int,
        title: str,
        body: str,
        buttons: Sequence[Tuple[str, str]],
        urgent: bool = False,
    ):
        """``buttons`` are ``(key, words)``; a click elsewhere is ``default``."""
        try:
            self._connect()
        except GLib.Error as error:
            self._logger.error(f"Notes: no session bus: {error}")
            return
        actions = ["default", tr("Open")]
        for key, words in buttons:
            actions += [key, words]
        self._bus.call(
            SERVICE,
            OBJECT,
            SERVICE,
            "Notify",
            GLib.Variant(
                "(susssasa{sv}i)",
                (
                    tr("Notes"),
                    0,
                    ICON,
                    title,
                    body,
                    actions,
                    {"urgency": GLib.Variant("y", 2 if urgent else 1)},
                    STAYS if urgent else -1,
                ),
            ),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            self._on_sent,
            note_id,
        )

    def _on_sent(self, bus, result, note_id):
        try:
            (number,) = bus.call_finish(result).unpack()
        except GLib.Error as error:
            self._logger.error(f"Notes: notification not sent: {error}")
            return
        self._notes[number] = note_id

    def _on_invoked(self, _bus, _sender, _path, _interface, _signal, values):
        number, key = values.unpack()
        note_id = self._notes.pop(number, None)
        if note_id is not None:
            self._on_action(note_id, key)
