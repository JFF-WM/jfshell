"""Tests: what jfremote reports and the words for it (_model.py)."""

import time

from src.plugins.experimental.jfremote import _model as model
from src.plugins.experimental.jfremote._model import with_screen


def test_a_phone_has_no_menu_unless_the_server_says_so():
    phones = model.parse_devices(
        {"devices": [{"id": "a"}, {"id": "b", "menu": "yes"}, {"id": "c", "menu": True}]}
    )
    assert [p.menu for p in phones] == [False, False, True]
    assert phones[0].allowed_outputs == []


def test_replies_of_another_shape_give_nothing():
    for reply in (None, [], {}, {"devices": None}, {"devices": [1, "x"]}):
        assert model.parse_devices(reply) == []
    assert model.parse_clients({"id": "x"}) == []


def test_switching_a_screen_on():
    assert with_screen([], "DP-1", True, ["DP-1"]) == ["DP-1"]
    assert with_screen(["DP*"], "DP-1", True, ["DP-1"]) == ["DP*"]


def test_switching_a_screen_off_keeps_the_others_of_its_pattern():
    shown = ["DP-1", "DP-2", "HDMI-A-1"]
    assert with_screen(["DP*", "OLD"], "DP-1", False, shown) == ["OLD", "DP-2"]
    assert with_screen(["DP-1"], "DP-1", False, shown) == []


def test_rules_without_a_drawn_screen():
    assert model.other_rules(["DP-1", "TRANSIENT*"], ["DP-1"]) == ["TRANSIENT*"]


def test_state_of_a_phone():
    state = model.State(
        clients=model.parse_clients([{"id": "a", "name": "Pixel"}]),
        sessions=model.parse_sessions(
            {
                "sessions": [
                    {"id": "2", "device_id": "b", "started": 50},
                    {"id": "1", "device_id": "b", "started": 20},
                ]
            }
        ),
    )
    assert state.is_live("a") and state.is_live("b") and not state.is_live("c")
    assert state.connected_since("b") == 20
    assert state.connected_since("a") == 0


def test_times():
    assert model.seen_text(0, 100) == "Never connected"
    assert model.seen_text(1000, 1030) == "Seen just now"
    assert model.seen_text(1000, 1000 + 7200) == "Seen 2 h ago"
    assert model.countdown(108.2) == "1:48"
    assert model.countdown(-3) == "0:00"
    assert str(time.localtime().tm_year) not in model.day(time.time())


def test_log_in_plain_words():
    for line, words in (
        ("paired device=My Phone id=ab access=view ip=1.2.3.4", "My Phone was paired"),
        ("access device=P id=ab now=view", "P may only watch"),
        ("outputs device=P id=ab allowed=none", "P may see no screen"),
        ("outputs device=P id=ab allowed=DP-1,DP-2", "P may see DP-1, DP-2"),
        ("menu device=P id=ab now=off", "P may not use the menu"),
        ("renamed device=Old -> New id=ab", "Old is now New"),
        (
            "failed attempt ip=1.2.3.4 GET /ws: no token -> locked out for 900s",
            "Turned away 1.2.3.4: no token, now blocked",
        ),
        ("failed pairing ip=1.2.3.4: wrong code", "Pairing refused to 1.2.3.4: wrong code"),
        ("refused device=P ip=1.2.3.4 GET /x: menu access is off", "Refused P: menu access is off"),
        ("refused device='P' ws command 'apps': menu access is off", "Refused P: menu access is off"),
        ("admin kicked session=1 kind=ws device=P", "P was disconnected"),
        ("something new", "something new"),
    ):
        assert model.log_text(line) == words


def test_activity_is_newest_first_and_counts_repeats():
    lines = [
        "2026-12-20 08:00:01 admin paused remote access",
        "2026-12-22 09:00:00 admin page opened",
        "2026-12-22 09:01:00 admin resumed remote access",
        "2026-12-22 09:01:30 admin page opened",
        "2026-12-22 09:02:00 admin resumed remote access",
        "not a log line",
    ]
    found = model.activity(lines, 10, today="2026-12-22")
    assert found == [
        ("09:02", "Access resumed (2 times)"),
        ("20 Dec 08:00", "Access paused"),
    ]
    assert len(model.activity(lines, 1, today="2026-12-22")) == 1


def test_qr_code_pixels():
    svg = (
        '<path fill="#ffffff" d="M0 0h3v3h-3z"/>'
        '<path stroke="#000000" d="M0 0.5h1m1 0h1m-3 1h2"/>'
    )
    pixels, side = model.qr_pixels(svg, 7)
    assert side == 6 and len(pixels) == 6 * 6 * 4
    dark = [[pixels[(y * side + x) * 4] == 0 for x in range(0, 6, 2)] for y in range(0, 6, 2)]
    assert dark == [[True, False, True], [True, True, False], [False] * 3]
