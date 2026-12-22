"""Tests for how the updates are sorted, written and read from the log."""

import asyncio
import subprocess
from datetime import date, datetime

import pytest

from src.plugins.experimental.universal_update import _providers
from src.plugins.experimental.universal_update._changes import (
    FIX,
    NEW,
    OTHER,
    REBUILT,
    format_day,
    format_size,
    kind,
    needs_restart,
    versions,
)
from src.plugins.experimental.universal_update._history import (
    parse_history,
    read_history,
    search,
)
from src.plugins.experimental.universal_update._parse import Update


@pytest.mark.parametrize(
    "old, new, expected, text",
    [
        ("7.3.10-1", "7.4-1", NEW, ("7.3.10", "7.", "4")),
        ("7.2.1-1.1", "7.3.0-1.1", NEW, ("7.2.1", "7.", "3.0")),
        ("1.7.3-1.1", "1.7.4-1.1", FIX, ("1.7.3", "1.7.", "4")),
        ("5.4.2-1.1", "5.4.2-2", REBUILT, ("5.4.2-1.1", "5.4.2-", "2")),
        ("1:2.0-1", "2:1.0-1", NEW, ("1:2.0-1", "", "2:1.0-1")),
        ("1:26.3.1-1", "1:26.3.2-1", FIX, ("26.3.1", "26.3.", "2")),
        ("1.2.3_1", "1.2.3_2", REBUILT, ("1.2.3_1", "1.2.3_", "2")),
        ("259-1", "260-1", NEW, ("259", "", "260")),
        ("7.4-1", "7.4.1-1", FIX, ("7.4", "7.", "4.1")),
        ("", "1.5", OTHER, ("", "1.5", "")),
    ],
)
def test_kind_and_versions(old, new, expected, text):
    update = Update("pkg", old, new)
    assert kind(update) == expected
    assert versions(update) == text


def test_restart_only_for_the_core_packages():
    core = ["linux", "linux-cachyos", "linux-lts", "nvidia-open-dkms", "systemd"]
    others = ["bpf", "cpupower", "linux-headers", "linux-cachyos-headers", "linuxqq"]
    others += ["linux-api-headers", "systemd-libs", "mesa-utils", "pam"]
    assert needs_restart(core + others) == core


def test_formats():
    today = date(2026, 12, 22)
    assert format_day(today, today) == "today"
    assert format_day(date(2026, 12, 21), today) == "yesterday"
    assert format_day(date(2026, 12, 19), today) == "3 days ago"
    assert format_size(300_000) == "less than 1 MB"
    assert format_size(48_200_000) == "48 MB"
    assert format_size(1_240_000_000) == "1.2 GB"


LOG = """\
[2019-05-01 08:00] [ALPM] upgraded bash (4.4-1 -> 5.0-1)
[2026-12-14T08:02:00-0300] [PACMAN] Running 'pacman -Syu'
[2026-12-14T08:02:10-0300] [ALPM] transaction started
[2026-12-14T08:02:11-0300] [ALPM] upgraded pam (1.7.2-1 -> 1.7.3-1)
[2026-12-14T08:02:12-0300] [ALPM] installed foo (1.0-1)
[2026-12-14T08:02:13-0300] [ALPM] upgraded Bar (1.0-1 -> 1.1-1)
[2026-12-14T08:06:00-0300] [ALPM] upgraded aur-thing (3-1 -> 4-1)
[2026-12-19T21:14:00-0300] [ALPM] downgraded pam (1.7.3-1 -> 1.7.2-1)
[broken] [ALPM] upgraded x (1 -> 2)
[2026-12-19T21:14:01-0300] [ALPM-SCRIPTLET] upgraded y (1 -> 2)
"""


def test_history_groups_what_was_updated_together():
    batches = parse_history(LOG)
    names = [[u.name for u in batch.updates] for batch in batches]
    assert names == [["pam"], ["aur-thing", "Bar", "pam"], ["bash"]]
    expected = datetime.fromisoformat("2026-12-14T08:02:11-03:00")
    assert batches[1].when == expected


def test_history_search_keeps_only_what_matches():
    found = search(parse_history(LOG), " PAM ")
    assert [batch.updates for batch in found] == [
        [Update("pam", "1.7.3-1", "1.7.2-1")],
        [Update("pam", "1.7.2-1", "1.7.3-1")],
    ]
    assert search(parse_history(LOG), "nope") == []


def test_history_without_a_log(tmp_path):
    assert read_history(str(tmp_path / "missing.log")) == []


@pytest.mark.parametrize(
    "script, expected",
    [
        ("echo 'pam 1.7.3-1 -> 1.7.4-1'", [Update("pam", "1.7.3-1", "1.7.4-1")]),
        ("exit 2", []),
        ("exit 1", None),
        ("exec sleep 5", None),
    ],
)
def test_a_failed_check_is_not_up_to_date(tmp_path, monkeypatch, script, expected):
    fake = tmp_path / "checkupdates"
    fake.write_text(f"#!/bin/sh\n{script}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    check = _providers.PacmanProvider().get_updates(asyncio, subprocess, 0.5)
    assert asyncio.run(check) == expected
