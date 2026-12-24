"""The hotkey client, with a socket in the place of jff."""

import socket
import struct

import pytest

from src.shared import global_hotkeys as hotkeys


def _message(object_id, opcode, body=b""):
    return struct.pack("=II", object_id, (8 + len(body)) << 16 | opcode) + body


def _global(name, interface):
    return _message(
        hotkeys.REGISTRY,
        0,
        struct.pack("=I", name) + hotkeys._string(interface) + struct.pack("=I", 1),
    )


def _requests(server):
    data = server.recv(65536)
    found = []
    while data:
        object_id, head = struct.unpack_from("=II", data)
        found.append((object_id, head & 0xFFFF, data[8 : head >> 16]))
        data = data[head >> 16 :]
    return found


@pytest.fixture
def client():
    ours, theirs = socket.socketpair()
    seen, problems = [], []
    keys = hotkeys.GlobalHotkeys("org.app", problems.append)
    keys.add("Ctrl+Alt+V", "Paste", lambda: seen.append("down"), lambda: seen.append("up"))
    keys.open(ours)

    def say(*messages):
        theirs.sendall(b"".join(messages))
        keys._on_readable()

    yield keys, theirs, say, seen, problems
    keys.close()
    theirs.close()


@pytest.mark.parametrize(
    "text, expected",
    (
        ("Ctrl+Alt+V", (False, ord("v"), 6)),
        ("super + shift + F9", (False, 0xFFC6, 9)),
        ("BTN_SIDE", (True, 0x113, 0)),
        ("Hyper+V", None),
        ("Ctrl+", None),
        ("Ctrl+Nothing", None),
    ),
)
def test_a_shortcut_is_read_as_people_write_it(text, expected):
    assert hotkeys.parse(text) == expected


def test_it_binds_what_was_added_and_hears_it(client):
    _keys, server, say, seen, problems = client
    assert [r[:2] for r in _requests(server)] == [(1, 1), (1, 0)]
    say(_global(9, "wl_shm"), _global(12, hotkeys.MANAGER))
    bind, app, create, about, trigger, commit = _requests(server)
    assert bind[:2] == (2, 0) and struct.unpack_from("=I", bind[2]) == (12,)
    assert app[2] == hotkeys._string("org.app")
    (hotkey,) = struct.unpack("=I", create[2])
    assert about == (hotkey, 1, hotkeys._string("Paste"))
    assert trigger == (hotkey, 3, struct.pack("=II", ord("v"), 6))
    assert commit == (hotkey, 5, b"")
    when = struct.pack("=II", 1, 1)
    say(_message(hotkey, 0), _message(hotkey, 3, when), _message(hotkey, 4, when))
    assert seen == ["down", "up"]
    assert problems == []


def test_a_message_may_come_in_pieces(client):
    _keys, server, say, _seen, _problems = client
    _requests(server)
    whole = _global(12, hotkeys.MANAGER)
    say(whole[:10])
    say(whole[10:])
    assert len(_requests(server)) == 6


def test_the_user_hears_why_it_does_not_work(client):
    _keys, server, say, _seen, problems = client
    say(_message(hotkeys.FIRST_SYNC, 0, struct.pack("=I", 0)))
    assert "global-hotkeys" in problems.pop()
    _requests(server)
    say(_global(12, hotkeys.MANAGER))
    (hotkey,) = struct.unpack("=I", _requests(server)[2][2])
    say(_message(hotkey, 1, struct.pack("=I", 0) + hotkeys._string("")))
    assert problems.pop() == "Ctrl+Alt+V is not available: it is in use"
