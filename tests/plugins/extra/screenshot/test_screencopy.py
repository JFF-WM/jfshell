"""A compositor with two monitors on the other end of a socket."""

import os
import socket
import struct
import threading

import pytest

from src.plugins.extra.screenshot import _screencopy as screencopy

SIZE = (3, 2)
GLOBALS = [
    (1, "wl_shm", 1),
    (2, "zwlr_screencopy_manager_v1", 3),
    (3, "wl_output", 4),
    (4, "wl_output", 4),
]
NAMES = {3: "DP-1", 4: "HDMI-A-2"}


class Compositor(threading.Thread):
    def __init__(self, offered=GLOBALS, fails=False):
        super().__init__(daemon=True)
        self.end, self.client = socket.socketpair()
        self.client.settimeout(5)
        self.offered, self.fails = offered, fails
        self.pointer = None
        self.kinds, self.fds = {}, []

    def tell(self, target, opcode, body=b""):
        head = struct.pack("=II", target, 8 + len(body) << 16 | opcode)
        self.end.sendall(head + body)

    def run(self):
        buffer = b""
        while True:
            data, fds, _, _ = socket.recv_fds(self.end, 65536, 4)
            if not data:
                return
            self.fds += fds
            buffer += data
            while len(buffer) >= 8:
                target, head = struct.unpack_from("=II", buffer)
                size = head >> 16
                if len(buffer) < size:
                    break
                body, buffer = buffer[8:size], buffer[size:]
                self.asked(target, head & 0xFFFF, body)

    def asked(self, target, opcode, body):
        numbers = struct.unpack(f"={len(body) // 4}I", body)
        if (target, opcode) == (1, 1):
            for name, interface, version in self.offered:
                text = screencopy._string(interface)
                number = struct.pack("=I", name)
                self.tell(2, 0, number + text + struct.pack("=I", version))
        elif (target, opcode) == (1, 0):
            self.tell(numbers[0], 0, struct.pack("=I", 0))
        elif target == 2:
            name, new = numbers[0], numbers[-1]
            interface = next(i for n, i, _ in GLOBALS if n == name)
            self.kinds[new] = (interface, name)
            if interface == "wl_output":
                self.tell(new, 4, screencopy._string(NAMES[name]))
        elif self.kinds.get(target, ("",))[0].startswith("zwlr_screencopy_manager"):
            frame, self.pointer, output = numbers
            self.kinds[frame] = ("frame", self.kinds[output][1])
            width, height = SIZE
            self.tell(
                frame, 0, struct.pack("=IIII", 875713112, width, height, width * 4)
            )
            self.tell(frame, 0, struct.pack("=IIII", 1, width, height, width * 4))
            self.tell(frame, 6)
        elif self.kinds.get(target, ("",))[0] == "frame":
            if self.fails:
                self.tell(target, 3)
                return
            pixel = bytes([self.kinds[target][1]] * 4)
            os.pwrite(self.fds.pop(0), pixel * SIZE[0] * SIZE[1], 0)
            self.tell(target, 2, b"\0" * 12)


def test_every_monitor_by_its_name():
    compositor = Compositor()
    compositor.start()
    frames = screencopy.grab(pointer=True, connection=compositor.client)
    assert {name: frame.data[0] for name, frame in frames.items()} == {
        "DP-1": 3,
        "HDMI-A-2": 4,
    }
    frame = frames["DP-1"]
    assert (frame.width, frame.height, frame.stride) == (3, 2, 12)
    assert len(frame.data) == 24
    assert compositor.pointer == 1


def test_one_monitor():
    compositor = Compositor()
    compositor.start()
    frames = screencopy.grab(only="HDMI-A-2", connection=compositor.client)
    assert list(frames) == ["HDMI-A-2"]
    assert compositor.pointer == 0


@pytest.mark.parametrize(
    "compositor, only",
    [
        (Compositor(offered=GLOBALS[:1] + GLOBALS[2:]), None),
        (Compositor(fails=True), None),
        (Compositor(), "DP-9"),
    ],
)
def test_why_there_is_no_picture(compositor, only):
    compositor.start()
    with pytest.raises(screencopy.ScreencopyError):
        screencopy.grab(only=only, connection=compositor.client)
