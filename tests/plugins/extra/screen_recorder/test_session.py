import struct

import pytest

from src.plugins.extra.screen_recorder._recording import (
    RecorderError,
    build_settings,
    string,
    u32,
)
from src.plugins.extra.screen_recorder import _session
from src.plugins.extra.screen_recorder._session import (
    DesktopRecorder,
    WINDOW_MANAGER,
)


class Logger:
    def info(self, *_):
        pass


def recorder(**over):
    values = dict(
        encoder="/usr/bin/jff-desktop-encode",
        out_file="/tmp/a.mp4",
        fps=30,
        crf=23,
        cursor=False,
        linear=False,
        codec="",
    )
    values.update(over)
    return DesktopRecorder(build_settings(**values), Logger())


LIST = 20


def toplevel(rec, handle):
    rec.handle(LIST, 0, u32(handle))


def describe(rec, handle, identifier, done=True):
    rec.handle(handle, 4, string(identifier))
    if done:
        rec.handle(handle, 1, b"")


def with_list():
    rec = recorder(window="3")
    rec.toplevels = LIST
    return rec


def test_the_window_is_found_by_its_jff_identifier():
    rec = with_list()
    for handle, ident in ((100, "jff-1"), (101, "jff-3"), (102, "jff-30")):
        toplevel(rec, handle)
        describe(rec, handle, ident)
    assert rec.window_handle("3") == 101


def test_a_window_whose_handle_is_not_done_is_not_found_yet():
    rec = with_list()
    toplevel(rec, 100)
    describe(rec, 100, "jff-3", done=False)
    assert rec.window_handle("3") is None


def test_a_closed_window_is_not_found():
    rec = with_list()
    toplevel(rec, 100)
    describe(rec, 100, "jff-3")
    rec.handle(100, 0, b"")
    assert rec.window_handle("3") is None


def test_events_of_other_objects_are_not_taken_for_a_window():
    rec = with_list()
    toplevel(rec, 100)
    describe(rec, 100, "jff-3")
    rec.handle(55, 4, string("jff-3"))
    assert list(rec.handles) == [100]


def test_the_toplevel_event_only_counts_on_the_bound_list():
    rec = recorder(window="3")
    rec.handle(LIST, 0, u32(100))
    assert rec.handles == {}


def test_find_window_binds_the_list_then_reports_a_missing_window():
    rec = recorder(window="9")
    calls = []

    def bind(interface, version, index=0):
        calls.append(interface)
        return LIST

    rec.bind = bind
    rec.roundtrip = lambda: calls.append("roundtrip")
    with pytest.raises(RecorderError, match="no window with id 9"):
        rec.find_window("9")
    assert calls == ["ext_foreign_toplevel_list_v1"] + ["roundtrip"] * 3


def test_find_window_returns_the_handle_that_the_roundtrips_brought():
    rec = recorder(window="3")

    def bind(interface, version, index=0):
        return LIST

    def roundtrip():
        if not rec.handles:
            toplevel(rec, 100)
            describe(rec, 100, "jff-3")

    rec.bind = bind
    rec.roundtrip = roundtrip
    assert rec.find_window("3") == 100


class Wire:
    def __init__(self):
        self.sent = []

    def send(self, obj, opcode, payload=b"", fds=()):
        self.sent.append((obj, opcode, payload))

    def close(self):
        pass


@pytest.fixture
def connect(monkeypatch):
    """A function that runs connect() against a fake compositor with some globals."""

    def run(rec, offered):
        wire = Wire()
        rec.globals = {name: [(i + 1, 1)] for i, name in enumerate(offered)}
        monkeypatch.setattr(_session, "Wire", lambda path: wire)
        rec.roundtrip = lambda: None
        rec.configured = True
        rec.connect()
        return wire

    return run


COPY = "ext_image_copy_capture_manager_v1"
LIST_IF = "ext_foreign_toplevel_list_v1"


def test_window_mode_needs_the_toplevel_list_and_its_source_manager(connect):
    rec = recorder(window="3")
    with pytest.raises(RecorderError, match=LIST_IF):
        connect(rec, [WINDOW_MANAGER, COPY])
    rec = recorder(window="3")
    with pytest.raises(RecorderError, match=WINDOW_MANAGER):
        connect(rec, [LIST_IF, COPY])


def test_window_mode_does_not_need_the_desktop_manager(connect):
    rec = recorder(window="3")
    rec.find_window = lambda window: 0xFF000001
    wire = connect(rec, [LIST_IF, WINDOW_MANAGER, COPY])
    create = [m for m in wire.sent if m[1] == 0 and len(m[2]) == 8]
    # create_source(source, handle) on the window manager
    assert any(struct.unpack("<II", p)[1] == 0xFF000001 for _, _, p in create)


def test_window_mode_asks_for_no_cursor_even_when_the_setting_is_on(connect):
    rec = recorder(window="3", cursor=True)
    rec.find_window = lambda window: 0xFF000001
    wire = connect(rec, [LIST_IF, WINDOW_MANAGER, COPY])
    session = next(p for _, op, p in wire.sent if op == 0 and len(p) == 12)
    assert struct.unpack("<III", session)[2] == 0


def test_a_monitor_recording_still_needs_the_desktop_manager(connect):
    rec = recorder()
    with pytest.raises(
        RecorderError, match="ext_desktop_image_capture_source_manager_v1"
    ):
        connect(rec, [COPY])


def test_a_monitor_recording_still_paints_the_cursor_when_asked(connect):
    rec = recorder(cursor=True)
    wire = connect(rec, ["ext_desktop_image_capture_source_manager_v1", COPY])
    session = next(p for _, op, p in wire.sent if op == 0 and len(p) == 12)
    assert struct.unpack("<III", session)[2] == 1
