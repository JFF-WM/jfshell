"""Tests: reading and changing the firewall (_firewall.py) and what is said about it."""

import os

import pytest

from src.plugins.experimental.jfremote import _model as model
from src.plugins.experimental.jfremote._firewall import (
    Firewall,
    Reader,
    as_network,
    command,
    parse_status,
)

HOME = "192.168.0.0/24"
STATUS = """\
Status: active
Logging: on (low)
Default: deny (incoming), allow (outgoing), disabled (routed)
New profiles: skip

To                         Action      From
--                         ------      ----
{rules}
"""


def ufw(*rules):
    return parse_status(STATUS.format(rules="\n".join(rules)))


@pytest.mark.parametrize(
    "rules, is_open",
    [
        ([], False),
        (["5000                       ALLOW IN    192.168.0.0/24"], True),
        (["5000                       ALLOW IN    192.168.1.0/24"], False),
        (["5000                       ALLOW IN    192.168.0.0/16   # phones"], True),
        (["5000                       ALLOW IN    192.168.0.7"], False),
        (["5000/tcp                   ALLOW IN    Anywhere"], False),
        (
            [
                "5000/tcp    ALLOW IN    Anywhere",
                "4000:6000/udp    LIMIT IN    Anywhere",
            ],
            True,
        ),
        (["80,5000 on wlan0           ALLOW IN    Anywhere"], True),
        (["5000 (v6)                  ALLOW IN    Anywhere (v6)"], False),
        (["Anywhere                   ALLOW IN    192.168.0.0/24"], True),
        (["5000    DENY IN    192.168.0.0/24", "5000    ALLOW IN    Anywhere"], False),
        (["5000                       ALLOW OUT   Anywhere"], False),
        (["Samba                      ALLOW IN    Anywhere"], False),
    ],
)
def test_is_the_port_open(rules, is_open):
    assert ufw(*rules).is_open(HOME, 5000) is is_open


def test_off_not_read_and_open_to_all():
    assert parse_status("Status: inactive\n") == Firewall()
    assert Firewall().is_open(HOME, 5000) is True
    assert Firewall("ufw").is_open(HOME, 5000) is None
    text = STATUS.format(rules="").replace("deny (incoming)", "allow (incoming)")
    assert parse_status(text).is_open(HOME, 5000) is True


def test_what_stays_open_for_nobody():
    found = ufw(
        "5000        ALLOW IN    192.168.1.0/24",
        "5000        ALLOW IN    192.168.1.9/24",
        "5000        ALLOW IN    192.168.0.0/24",
        "5000        ALLOW IN    Anywhere",
        "22          ALLOW IN    192.168.1.0/24",
    )
    assert found.left_open([HOME], 5000) == ["192.168.1.0/24"]


def test_networks_as_they_are_typed():
    assert as_network(" 192.168.1.7/24 ") == "192.168.1.0/24"
    assert as_network("192.168.1.7") == "192.168.1.7/32"
    assert as_network("0.0.0.0/0") is None and as_network("home; reboot") is None
    assert command("ufw", HOME, 5000) == f"sudo ufw allow from {HOME} to any port 5000"


def test_one_password_changes_and_reads(tmp_path, monkeypatch):
    for name, text in {
        "pkexec": '#!/bin/sh\nshift\nexec "$@"\n',
        "ufw": '#!/bin/sh\necho "$@" >> $UFW_LOG\n'
        "[ $1 = status ] && printf 'Status: active\\n5000   ALLOW IN   192.168.0.0/24\\n'\n"
        "exit 0\n",
    }.items():
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    monkeypatch.setenv("UFW_LOG", str(tmp_path / "log"))
    (tmp_path / "ufw.conf").write_text("ENABLED=yes\n")
    (tmp_path / "user.rules").write_text("")

    reader = Reader(tmp_path / "cache" / "ufw.json", tmp_path)
    assert reader.read() == Firewall("ufw")
    found, error = reader.ask(5000, [("allow", HOME), ("delete", "192.168.1.0/24")])
    assert (found.is_open(HOME, 5000), error) == (True, "")
    assert (tmp_path / "log").read_text().splitlines() == [
        f"allow from {HOME} to any port 5000",
        "delete allow from 192.168.1.0/24 to any port 5000",
        "status verbose",
    ]
    assert reader.read() == found
    os.utime(tmp_path / "user.rules", ns=(1, 1))  # changed by someone else
    assert reader.read() == Firewall("ufw")
    (tmp_path / "ufw").write_text("#!/bin/sh\necho 'ERROR: no' >&2\nexit 1\n")
    assert reader.ask(5000, [("allow", HOME)]) == (None, "ERROR: no")
    (tmp_path / "pkexec").write_text("#!/bin/sh\nexit 126\n")
    assert reader.ask(5000) == (None, "")


def test_a_terminal_asks_where_there_is_no_password_dialog(tmp_path, monkeypatch):
    for name, text in {
        "pkexec": "echo 'Error: No authentication agent found.' >&2; exit 127",
        "kitty": 'exec "$@"',
        "sudo": 'exec "$@"',
        "ufw": "echo 'Status: active'; echo '5000   ALLOW IN   192.168.0.0/24'",
    }.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{text}\n")
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    reader = Reader(tmp_path / "ufw.json", tmp_path)
    found, error = reader.ask(5000, [("allow", HOME)])
    assert found.is_open(HOME, 5000) and error == ""
    (tmp_path / "sudo").write_text("#!/bin/sh\nexit 1\n")
    assert reader.ask(5000) == (None, "")


def test_what_is_said_about_it():
    own = [{"name": "wlan0", "network": HOME}]
    state = model.State(
        status={"networks": ["192.168.1.0/24"], "own_networks": own, "port": 5000},
        firewall=Firewall(),
    )
    assert HOME in model.network_problem(state)
    state.status["networks"] = [HOME]
    assert model.network_problem(state) == model.pairing_warning(state) == ""
    state.firewall = Firewall("ufw")
    assert model.network_problem(state) == "" and "5000" in model.pairing_warning(state)
    state.firewall = ufw()
    assert "5000" in model.network_problem(state)
    state.sessions = [
        model.LiveSession("1", "a", "Pixel", "ws", "192.168.0.9", "", 0.0)
    ]
    assert model.network_problem(state) == model.pairing_warning(state) == ""
    state.status = {}  # an older jfremote
    assert model.network_problem(state) == model.pairing_warning(state) == ""
