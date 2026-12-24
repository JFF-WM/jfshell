"""Shortcuts that work whatever window has the keyboard (xx-hotkey-v1).

jff offers the protocol with ``global-hotkeys`` in its config. GTK does not know it,
so this is a small Wayland client of its own: one connection, no surfaces.
"""

import os
import socket
import struct
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from gi.repository import Gdk, GLib  # pyright: ignore

from src.shared.i18n import tr



MANAGER = "xx_hotkey_manager_v1"
DISPLAY, REGISTRY, FIRST_SYNC = 1, 2, 3
MODIFIERS = {
    "shift": 1,
    "ctrl": 2,
    "control": 2,
    "alt": 4,
    "super": 8,
    "logo": 8,
    "win": 8,
}
BUTTONS = {
    "btn_side": 0x113,
    "btn_extra": 0x114,
    "btn_forward": 0x115,
    "btn_back": 0x116,
    "btn_task": 0x117,
}
# Requests
GET_REGISTRY, SYNC, BIND = 1, 0, 0
SET_APP_ID, CREATE = 1, 2
SET_DESCRIPTION, SET_KEY, SET_BUTTON, COMMIT = 1, 3, 4, 5
# Events of a hotkey
BOUND, DENIED, REVOKED, TRIGGERED, RELEASED = range(5)


def parse(shortcut: str) -> Optional[Tuple[bool, int, int]]:
    """``Ctrl+Alt+V`` as (is a mouse button, its code, modifiers), None when it is not one."""
    *modifiers, key = [part.strip() for part in shortcut.split("+")]
    bits = 0
    for name in modifiers:
        if name.lower() not in MODIFIERS:
            return None
        bits |= MODIFIERS[name.lower()]
    if key.lower() in BUTTONS:
        return True, BUTTONS[key.lower()], bits
    # As the key gives it without Shift
    name = key.lower() if len(key) == 1 else key
    code = Gdk.unicode_to_keyval(ord(name)) if len(name) == 1 else 0
    code = code or Gdk.keyval_from_name(name)
    if not code or code == Gdk.KEY_VoidSymbol:
        return None
    return False, code, bits


@dataclass
class Hotkey:
    shortcut: str
    description: str
    on_press: Callable[[], None]
    on_release: Callable[[], None]


def _string(text: str) -> bytes:
    data = text.encode() + b"\0"
    return struct.pack("=I", len(data)) + data + b"\0" * (-len(data) % 4)


def _read_string(body: bytes, at: int) -> str:
    (length,) = struct.unpack_from("=I", body, at)
    return body[at + 4 : at + 3 + length].decode("utf-8", "replace")


class GlobalHotkeys:
    """Binds shortcuts for as long as it is open. Everything runs in the GTK thread.

    Args:
        on_problem: Told in words the user understands why a shortcut does not work.
    """

    def __init__(self, app_id: str, on_problem: Callable[[str], None]):
        self._app_id = app_id
        self._on_problem = on_problem
        self._wanted: List[Hotkey] = []
        self._bound: Dict[int, Hotkey] = {}
        self._offered = False
        self._next_id = FIRST_SYNC + 1
        self._socket: Optional[socket.socket] = None
        self._source = 0
        self._buffer = b""

    def add(self, shortcut, description, on_press, on_release) -> bool:
        """Before ``open``. False when ``shortcut`` is not one."""
        if parse(shortcut) is None:
            self._on_problem(
                tr(
                    "“{shortcut}” is not a shortcut. Write it like Ctrl+Alt+V.",
                    shortcut=shortcut,
                )
            )
            return False
        self._wanted.append(Hotkey(shortcut, description, on_press, on_release))
        return True

    def open(self, connection: Optional[socket.socket] = None) -> bool:
        if connection is None:
            path = os.path.join(
                os.environ.get("XDG_RUNTIME_DIR", ""),
                os.environ.get("WAYLAND_DISPLAY") or "wayland-0",
            )
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connection.connect(path)
            except OSError as e:
                connection.close()
                self._on_problem(tr("The shortcut could not be set: {e}", e=e))
                return False
        self._socket = connection
        self._send(DISPLAY, GET_REGISTRY, struct.pack("=I", REGISTRY))
        self._send(DISPLAY, SYNC, struct.pack("=I", FIRST_SYNC))
        self._source = GLib.io_add_watch(
            connection.fileno(),
            GLib.PRIORITY_HIGH,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self._on_readable,
        )
        return True

    def close(self) -> None:
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        self._bound.clear()

    # The wire

    def _send(self, object_id: int, opcode: int, body: bytes = b"") -> None:
        if self._socket is not None:
            size = 8 + len(body)
            head = struct.pack("=II", object_id, size << 16 | opcode)
            self._socket.sendall(head + body)

    def _on_readable(self, *_) -> bool:
        try:
            data = self._socket.recv(65536)
        except OSError:
            data = b""
        if not data:
            self._source = 0
            self.close()
            return False
        self._buffer += data
        while len(self._buffer) >= 8:
            object_id, head = struct.unpack_from("=II", self._buffer)
            size = head >> 16
            if len(self._buffer) < size:
                break
            body, self._buffer = self._buffer[8:size], self._buffer[size:]
            self._event(object_id, head & 0xFFFF, body)
        return self._socket is not None

    def _event(self, object_id: int, opcode: int, body: bytes) -> None:
        if object_id == REGISTRY and opcode == 0:
            (name,) = struct.unpack_from("=I", body)
            if _read_string(body, 4) == MANAGER:
                self._bind_all(name)
        elif object_id == FIRST_SYNC:
            if not self._offered:
                self._on_problem(
                    tr(
                        "jff does not offer global shortcuts. Add “global-hotkeys #true” to its config."
                    )
                )
        elif object_id == DISPLAY and opcode == 0:
            self._on_problem(
                tr(
                    "jff refused the shortcut: {read_string}",
                    read_string=_read_string(body, 8),
                )
            )
        elif object_id in self._bound:
            self._hotkey_event(self._bound[object_id], opcode, body)

    def _hotkey_event(self, hotkey: Hotkey, opcode: int, body: bytes) -> None:
        if opcode == TRIGGERED:
            hotkey.on_press()
        elif opcode == RELEASED:
            hotkey.on_release()
        elif opcode == DENIED:
            (reason,) = struct.unpack_from("=I", body)
            why = _read_string(body, 4) or (
                tr("it is in use") if reason == 0 else tr("not allowed")
            )
            self._on_problem(
                tr(
                    "{shortcut} is not available: {why}",
                    shortcut=hotkey.shortcut,
                    why=why,
                )
            )
        elif opcode == REVOKED:
            why = _read_string(body, 0) or tr("jff took it back")
            self._on_problem(
                tr(
                    "{shortcut} stopped working: {why}",
                    shortcut=hotkey.shortcut,
                    why=why,
                )
            )

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def _bind_all(self, name: int) -> None:
        """Also when ``global-hotkeys`` is turned on later."""
        self._offered = True
        self._bound.clear()
        manager = self._new_id()
        self._send(
            REGISTRY,
            BIND,
            struct.pack("=I", name) + _string(MANAGER) + struct.pack("=II", 1, manager),
        )
        self._send(manager, SET_APP_ID, _string(self._app_id))
        for hotkey in self._wanted:
            is_button, code, modifiers = parse(hotkey.shortcut)
            new = self._new_id()
            self._bound[new] = hotkey
            self._send(manager, CREATE, struct.pack("=I", new))
            self._send(new, SET_DESCRIPTION, _string(hotkey.description))
            trigger = SET_BUTTON if is_button else SET_KEY
            self._send(new, trigger, struct.pack("=II", code, modifiers))
            self._send(new, COMMIT)
