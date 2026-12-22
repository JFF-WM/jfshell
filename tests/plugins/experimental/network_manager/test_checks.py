import asyncio
import socket
import threading

import pytest

from src.plugins.experimental.network_manager import _checks
from src.plugins.experimental.network_manager._checks import (
    check_dns,
    Cable,
    Results,
    ask_dns,
    diagnose,
    dns_answered,
    dns_query,
    format_rate,
    format_speed,
    knock,
    read_cables,
)
from src.plugins.experimental.network_manager._network_parse import ActiveConnection

WIRED = ActiveConnection("ethernet", "enp5s0", "Cable", "10.0.0.2", "10.0.0.1")
WIFI = ActiveConnection("wifi", "wlan0", "Matrix", "10.0.0.2", "10.0.0.1", signal=80)
GIGABIT = [Cable("enp5s0", True, 1000)]


def states(report):
    return [stop.state for stop in report.stops]


def test_everything_works():
    report = diagnose(WIRED, GIGABIT, Results(0.4, 6, 18))
    assert (report.title, report.fault) == ("You are online", False)
    assert [s.value for s in report.stops] == ["1 Gb/s", "<1 ms", "6 ms", "18 ms"]
    assert diagnose(WIFI, [], Results(2, 6, 18)).stops[0][:2] == ("Wi-Fi", "80%")


def test_a_router_that_never_answers_is_fine_while_the_rest_does():
    report = diagnose(WIRED, GIGABIT, Results(None, 6, 18))
    assert not report.fault
    assert states(report) == ["ok", "wait", "ok", "ok"]


@pytest.mark.parametrize(
    "results, title, expected",
    [
        (Results(1, None, 18), "Site names don't open", ["ok", "ok", "bad", "ok"]),
        (Results(1, None, None), "Your router has no internet", ["ok", "ok", "wait", "bad"]),
        (Results(None, None, None), "Your router isn't answering", ["ok", "bad", "wait", "wait"]),
    ],
)
def test_faults_are_told_apart(results, title, expected):
    report = diagnose(WIRED, GIGABIT, results)
    assert (report.title, report.fault, report.action) == (title, True, "retry")
    assert states(report) == expected


def test_only_the_test_address_out_of_reach_is_no_fault():
    report = diagnose(WIRED, GIGABIT, Results(1, 6, None))
    assert not report.fault
    assert states(report)[3] == "warn"


def test_a_slow_cable_and_a_weak_signal_warn():
    slow = diagnose(WIRED, [Cable("enp5s0", True, 100)], Results(1, 6, 18))
    assert states(slow)[0] == "warn" and "100 Mb/s" in slow.detail
    weak = ActiveConnection("wifi", "wlan0", "M", signal=20)
    assert states(diagnose(weak, [], Results(1, 6, 18)))[0] == "warn"


def test_no_connection():
    assert diagnose(None, [], None).title == "You are not connected"
    unplugged = diagnose(None, [Cable("enp5s0", False, 0)], None)
    assert (unplugged.title, unplugged.action) == ("The cable is unplugged", "")
    assert diagnose(None, [Cable("enp5s0", True, 1000)], None).action == "connect"


def test_no_results_yet():
    report = diagnose(WIRED, GIGABIT, None)
    assert not report.fault
    assert states(report) == ["ok", "wait", "wait", "wait"]


def test_formats():
    assert format_speed(2500) == "2.5 Gb/s"
    assert format_speed(0) == "Connected"
    assert format_rate(310_400) == "310 KB/s"
    assert format_rate(4_230_000) == "4.2 MB/s"


def test_dns_answered():
    def reply(flags, query_id=7):
        return query_id.to_bytes(2, "big") + flags.to_bytes(2, "big") + bytes(8)

    assert dns_query("a.bc", 7)[12:18] == b"\x01a\x02bc\x00"
    assert dns_answered(reply(0x8180), 7)  # found
    assert dns_answered(reply(0x8183), 7)  # no such name
    assert not dns_answered(reply(0x8182), 7)  # server failure
    assert not dns_answered(reply(0x8180, 8), 7)
    assert not dns_answered(b"", 7)


def test_ask_dns():
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))

    def answer():
        query, client = server.recvfrom(512)
        server.sendto(query[:2] + b"\x81\x83" + query[4:], client)

    threading.Thread(target=answer, daemon=True).start()
    port = server.getsockname()[1]
    assert ask_dns("127.0.0.1", port) is not None
    assert ask_dns("127.0.0.1", port, timeout=0.05) is None  # nobody answers now
    server.close()


def test_read_cables(tmp_path):
    def card(name, wifi=False, **files):
        (tmp_path / name / "device").mkdir(parents=True)
        if wifi:
            (tmp_path / name / "phy80211").mkdir()
        for file, text in files.items():
            (tmp_path / name / file).write_text(text)

    card("enp5s0", type="1", carrier="1", speed="1000")
    card("enp6s0", type="1", carrier="0", speed="-1")
    card("enp7s0", type="1")
    card("wlan0", wifi=True, type="1", carrier="1")
    (tmp_path / "br0").mkdir()
    assert read_cables(str(tmp_path)) == [
        Cable("enp5s0", True, 1000),
        Cable("enp6s0", False, 0),
        Cable("enp7s0", None, 0),
    ]


def test_a_refused_connection_proves_the_router_is_there():
    # nothing listens on these ports here, so this machine refuses them
    assert asyncio.run(knock("127.0.0.1")) is not None
    assert asyncio.run(knock("--")) is None


@pytest.mark.parametrize("servers", [[], ["192.0.2.1"], ["127.0.0.1"]])
def test_dns_works_when_programs_find_sites(monkeypatch, servers):
    """No server listed, or one that ignores or refuses our question."""
    monkeypatch.setattr(_checks, "look_up", lambda name: 12.0)
    monkeypatch.setattr(_checks, "ask_dns", lambda server: None)
    assert asyncio.run(check_dns(servers)) == 12.0


def test_one_site_found_is_enough(monkeypatch):
    monkeypatch.setattr(
        _checks, "look_up", lambda name: 9.0 if name == "wikipedia.org" else None
    )
    monkeypatch.setattr(_checks, "ask_dns", lambda server: None)
    assert asyncio.run(check_dns(["10.0.0.1"])) == 9.0


def test_dns_is_broken_when_nothing_answers(monkeypatch):
    monkeypatch.setattr(_checks, "look_up", lambda name: None)
    monkeypatch.setattr(_checks, "ask_dns", lambda server: None)
    assert asyncio.run(check_dns(["10.0.0.1"])) is None


def test_the_delay_of_the_server_comes_first(monkeypatch):
    monkeypatch.setattr(_checks, "look_up", lambda name: 0.1)  # from a cache
    monkeypatch.setattr(_checks, "ask_dns", lambda server: 6.0)
    assert asyncio.run(check_dns(["10.0.0.1"])) == 6.0
