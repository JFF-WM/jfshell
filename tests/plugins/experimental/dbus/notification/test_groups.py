"""Tests: how the history is grouped (_groups.py)."""

import time
from datetime import date

import pytest

from src.plugins.experimental.dbus.notification._groups import (
    app_title,
    cleared_text,
    group_by_app,
    is_screenshot,
    picture_of,
    threads,
    time_text,
)


def item(number, app="WhatsApp", summary="Ana", body="Hi", **extra):
    stamp = f"2026-12-22 10:{number:02d}:00"
    return {
        "id": number,
        "app_name": app,
        "summary": summary,
        "body": body,
        "hints": {},
        "timestamp": stamp,
        **extra,
    }


def ids(items):
    return [entry["id"] for entry in items]


def test_groups_follow_their_newest_notification():
    gone = "/gone/Screenshot from 2026.png\nCopied to the clipboard."
    history = [
        item(9, "jff", "Screenshot saved", gone),
        item(8),
        item(7, "jff", "Something else", "text"),
        item(6, "jff", "HDR screenshot saved", gone),
        item(5, "whatsapp", "Bia"),
    ]
    groups = group_by_app(history)
    assert [(g.title, ids(g.items)) for g in groups] == [
        ("Screenshots", [9, 6]),
        ("WhatsApp", [8, 5]),
        ("jff", [7]),
    ]
    assert groups[0].is_screenshots and not groups[2].is_screenshots
    assert group_by_app([]) == []


def test_screenshots_and_their_pictures(tmp_path):
    shot = tmp_path / "Screenshot from 2026-12-22.png"
    shot.write_bytes(b"x")
    saved = item(1, "jff", "Screenshot saved", f"{shot}\nCopied")
    assert is_screenshot(saved) and picture_of(saved) == str(shot)
    hinted = item(1, "jff", "Screenshot saved", "test", hints={"image-path": str(shot)})
    assert is_screenshot(hinted) and picture_of(hinted) == str(shot)
    assert not is_screenshot(item(1, "jff", "Screenshot failed", "No folder"))
    assert not is_screenshot(item(1, body=str(shot)))
    deleted = item(1, "jff", "Screenshot saved", "/gone/a b.png\nCopied")
    assert is_screenshot(deleted) and picture_of(deleted) == ""


def test_threads():
    found = threads([item(5), item(4, summary="Bia"), item(3)])
    assert [(t.title, ids(t.items)) for t in found] == [("Ana", [5, 3]), ("Bia", [4])]


def test_app_title():
    assert app_title("firefox") == "Firefox"
    assert app_title("jff") == "jff"
    assert app_title("notify-send") == app_title("") == "Other"


@pytest.fixture
def in_brazil(monkeypatch):
    monkeypatch.setenv("TZ", "America/Sao_Paulo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_times_are_local(in_brazil):
    today = date(2026, 12, 22)
    assert time_text("2026-12-22 10:55:30", today) == "07:55"
    # Already the 22nd in UTC, still the 21st at home.
    assert time_text("2026-12-22 01:30:00", today) == "Yesterday 22:30"
    assert time_text("2026-12-19 15:00:00", today) == "19/12 12:00"
    assert time_text("", today) == ""


def test_cleared_text():
    assert cleared_text(1) == "Notification cleared"
    assert cleared_text(6) == "6 notifications cleared"
