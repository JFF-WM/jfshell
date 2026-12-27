"""Pictures of the monitors, straight from the compositor (wlr-screencopy-unstable-v1).

GTK can't take them, so this is a small Wayland client: one connection for as long as
the pictures take. It blocks, so it is not for the GTK thread.
"""

import mmap
import os
import socket
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

DISPLAY, REGISTRY = 1, 2
MANAGER, OUTPUT, SHM = "zwlr_screencopy_manager_v1", "wl_output", "wl_shm"
# Events
OUTPUT_NAME = 4
BUFFER, READY, FAILED, BUFFER_DONE = 0, 2, 3, 6
ARGB, XRGB = 0, 1
TIMEOUT = 5.0


class ScreencopyError(Exception):
    """Says why there is no picture, for the log."""


@dataclass
class Frame:
    """What a monitor shows: four bytes a pixel, blue, green, red and one to ignore."""

    width: int
    height: int
    stride: int
    data: bytes = field(repr=False)


def _string(text: str) -> bytes:
    data = text.encode() + b"\0"
    return struct.pack("=I", len(data)) + data + b"\0" * (-len(data) % 4)


def _read_string(body: bytes, at: int = 0) -> str:
    (length,) = struct.unpack_from("=I", body, at)
    return body[at + 4 : at + 3 + length].decode("utf-8", "replace")


class _Client:
    def __init__(self, connection: socket.socket) -> None:
        self._socket = connection
        self._buffer = b""
        self._next = REGISTRY

    def new_id(self) -> int:
        self._next += 1
        return self._next

    def send(self, target: int, opcode: int, body: bytes = b"", fd=None) -> None:
        message = struct.pack("=II", target, 8 + len(body) << 16 | opcode) + body
        if fd is None:
            self._socket.sendall(message)
        else:
            socket.send_fds(self._socket, [message], [fd])

    def event(self) -> Tuple[int, int, bytes]:
        """The next event: who it is from, its number and what it brings."""
        while True:
            if len(self._buffer) >= 8:
                target, head = struct.unpack_from("=II", self._buffer)
                size = head >> 16
                if len(self._buffer) >= size:
                    body, self._buffer = self._buffer[8:size], self._buffer[size:]
                    if target == DISPLAY and head & 0xFFFF == 0:
                        raise ScreencopyError(_read_string(body, 8))
                    return target, head & 0xFFFF, body
            data = self._socket.recv(65536)
            if not data:
                raise ScreencopyError("the compositor closed the connection")
            self._buffer += data

    def until_synced(self) -> List[Tuple[int, int, bytes]]:
        """Every event up to what was asked so far."""
        done = self.new_id()
        self.send(DISPLAY, 0, struct.pack("=I", done))
        events = []
        while (event := self.event())[0] != done:
            events.append(event)
        return events


def _connect() -> socket.socket:
    path = os.path.join(
        os.environ.get("XDG_RUNTIME_DIR", ""),
        os.environ.get("WAYLAND_DISPLAY") or "wayland-0",
    )
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(TIMEOUT)
    try:
        connection.connect(path)
    except OSError:
        connection.close()
        raise
    return connection


def grab(
    pointer: bool = False,
    only: Optional[str] = None,
    connection: Optional[socket.socket] = None,
) -> Dict[str, Frame]:
    """What the monitors show now, by the name of the monitor.

    Args:
        pointer: Whether the pointer is in the pictures.
        only: Name of the one monitor to take, None for all of them.

    Raises:
        ScreencopyError: The compositor gave no picture.
    """
    try:
        with connection or _connect() as opened:
            return _grab(_Client(opened), pointer, only)
    except (OSError, struct.error) as err:
        raise ScreencopyError(str(err)) from err


def _grab(client: _Client, pointer: bool, only: Optional[str]) -> Dict[str, Frame]:
    client.send(DISPLAY, 1, struct.pack("=I", REGISTRY))
    bound: Dict[str, List[int]] = {MANAGER: [], OUTPUT: [], SHM: []}
    wanted = {MANAGER: 3, OUTPUT: 4, SHM: 1}
    for target, opcode, body in client.until_synced():
        if target != REGISTRY or opcode != 0:
            continue
        (name,) = struct.unpack_from("=I", body)
        interface = _read_string(body, 4)
        (offered,) = struct.unpack("=I", body[-4:])
        if interface not in wanted or offered < wanted[interface]:
            continue
        new = client.new_id()
        client.send(
            REGISTRY,
            0,
            struct.pack("=I", name)
            + _string(interface)
            + struct.pack("=II", wanted[interface], new),
        )
        bound[interface].append(new)
    if not bound[MANAGER] or not bound[SHM]:
        raise ScreencopyError("the compositor has no wlr-screencopy")
    names = {
        target: _read_string(body)
        for target, opcode, body in client.until_synced()
        if target in bound[OUTPUT] and opcode == OUTPUT_NAME
    }
    frames = {}
    for output, name in names.items():
        if only in (None, name):
            frames[name] = _copy(
                client, bound[MANAGER][0], bound[SHM][0], output, pointer
            )
    if not frames:
        raise ScreencopyError(f"there is no monitor {only}" if only else "no monitors")
    return frames


def _copy(client: _Client, manager: int, shm: int, output: int, pointer: bool) -> Frame:
    frame = client.new_id()
    client.send(manager, 0, struct.pack("=IiI", frame, int(pointer), output))
    offer = None
    memory = None
    try:
        while True:
            target, opcode, body = client.event()
            if target != frame:
                continue
            if opcode == BUFFER:
                found = struct.unpack("=IIII", body)
                if found[0] in (ARGB, XRGB):
                    offer = found
            elif opcode == BUFFER_DONE:
                if offer is None:
                    raise ScreencopyError("no pixel format this knows")
                kind, width, height, stride = offer
                memory = os.memfd_create("jfshell-screenshot", os.MFD_CLOEXEC)
                os.ftruncate(memory, stride * height)
                pool, buffer = client.new_id(), client.new_id()
                size = struct.pack("=Ii", pool, stride * height)
                client.send(shm, 0, size, fd=memory)
                shape = (buffer, 0, width, height, stride, kind)
                client.send(pool, 0, struct.pack("=IiiiiI", *shape))
                client.send(frame, 0, struct.pack("=I", buffer))
            elif opcode == READY:
                _, width, height, stride = offer
                with mmap.mmap(memory, stride * height) as pixels:
                    return Frame(width, height, stride, pixels[:])
            elif opcode == FAILED:
                raise ScreencopyError("the compositor could not draw the monitor")
    finally:
        if memory is not None:
            os.close(memory)
