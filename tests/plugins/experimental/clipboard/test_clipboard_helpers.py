"""Tests: what a copied text is and what is made of it (_clipboard_helpers.py)."""

import time

import pytest

from src.plugins.experimental.clipboard import _clipboard_helpers as clips
from src.plugins.experimental.clipboard._clipboard_helpers import Clip, kind_of


@pytest.mark.parametrize(
    "text, kind",
    [
        ("https://github.com/killown/jff", "link"),
        ("see https://github.com", "text"),
        ("#3EA6FF", "color"),
        ("hsl(208, 100%, 62%)", "color"),
        ("#12345", "text"),
        ("git add -A src/plugins", "code"),
        ("make sure that it works", "text"),
        ("def paste(self):\n    text = self.now()\n    return text", "code"),
        ('{"ok": true}', "code"),
        ("Meeting moved to Thursday\nat ten, same room", "text"),
        ("Thanks (a lot)!", "text"),
        ("/no/such/file", "text"),
    ],
)
def test_kinds(text, kind):
    assert kind_of(text) == kind


@pytest.mark.parametrize(
    "text",
    ["Xk9#vQ2!mZp4Lw", "ghp_abcdefghijklmnopqrstuvwxyz0123", "aK7dP2xQ9mL4vT8z"],
)
def test_passwords_and_tokens(text):
    assert clips.is_forgotten(text)


@pytest.mark.parametrize(
    "text",
    [
        "Hello World 123!",
        "ScreenRecorder2",
        "src/plugins/Foo_Bar1.py",
        "me.Name1@example.com",
        "https://a.b/Xk9#vQ2!mZp4Lw",
        "0957f42bf2d08a56e391e",
        "550e8400-e29b-41d4-a716-446655440000",
        "jfshell-3.0.1-Beta2",
        "org.gnome.Settings-3",
        "getValue2(x)",
        "short1A!",
        "iPhone15ProMax",
        "+55 11 91234-5678",
    ],
)
def test_everyday_texts_are_no_passwords(text):
    assert not clips.is_forgotten(text)


def test_an_entry_can_be_kept_as_plain():
    assert Clip(1, "Xk9#vQ2!mZp4Lw").secret
    assert not Clip(1, "Xk9#vQ2!mZp4Lw", plain=True).secret


def test_files(tmp_path):
    one, two = tmp_path / "a b.png", tmp_path / "c.txt"
    one.write_text("x")
    two.write_text("x")
    assert Clip(1, one.as_uri()).image == str(one)
    both = Clip(1, f"copy\n{one.as_uri()}\n{two.as_uri()}")
    assert both.kind == "files" and both.paths == [str(one), str(two)]
    assert clips.title_of(both, 50) == "a b.png and 1 more"
    assert clips.file_paths(f"{one}\n/no/such") == []


def test_without_tracking():
    clean = clips.without_tracking
    assert clean("https://a.b/x?utm_source=m&id=3&fbclid=z#top") == "https://a.b/x?id=3#top"
    assert clean("https://youtu.be/x?si=abc") == "https://youtu.be/x"
    assert clean("https://a.b/?si=abc&q=a+b") == "https://a.b/?si=abc&q=a+b"


def test_colors():
    assert clips.parse_color("#fff") == (255, 255, 255)
    assert clips.color_forms((62, 166, 255)) == [
        "#3EA6FF",
        "rgb(62, 166, 255)",
        "hsl(208, 100%, 62%)",
    ]


def test_a_hidden_password_is_not_searched():
    clip = Clip(1, "Xk9#vQ2!mZp4Lw", app="org.keepassxc.KeePassXC")
    assert not clips.matches(clip, "Xk9", "KeePassXC")
    assert clips.matches(clip, "keepass", "KeePassXC")
    assert clips.title_of(clip, 50) == "•" * 8


def test_search_looks_at_every_word_everywhere():
    clip = Clip(1, "file:///x.png", app="firefox", words="Turn it on")
    assert clips.matches(clip, "TURN firefox", "Firefox")
    assert not clips.matches(clip, "turn chrome", "Firefox")


def test_groups():
    now = time.mktime((2026, 12, 22, 9, 0, 0, 0, 0, -1))
    group = lambda ago, **kw: clips.group_of(Clip(1, "x", time=now - ago, **kw), now)
    assert group(60) == "Today"
    assert group(10 * 3600) == "Yesterday"
    assert group(5 * 86400) == "Earlier"
    assert group(60, pinned=True) == "Pinned"


def test_joining():
    picture = Clip(2, "x")
    picture.kind, picture.words = "image", "words"
    assert clips.joined([Clip(1, "a\n"), picture, Clip(3, "b")]) == "a\nwords\nb"


def test_paste_keys():
    for app in ("kitty", "foot", "org.gnome.Console", "com.mitchellh.ghostty", "xterm"):
        assert clips.paste_key(app) == "ctrl+shift+v"
    for app in ("firefox", "org.gnome.Nautilus", "football-manager", "org.mario", ""):
        assert clips.paste_key(app) == "ctrl+v"
    assert clips.paste_key("My.App", "other, my.app") == "ctrl+shift+v"


def test_a_secret_in_a_text_is_hidden_everywhere_but_pasted():
    clip = Clip(1, "HOST=a\nDB_PASSWORD=hunter2")
    assert not clip.secret and "hunter2" not in clip.shown
    assert clips.title_of(Clip(1, "PASSWORD=hunter2"), 50) == "PASSWORD=" + "•" * 8
    assert not clips.matches(clip, "hunter2", "")
    assert clips.matches(clip, "db_password", "")
    assert clips.joined([clip]).endswith("hunter2")
    assert not clips.joined([clip], shown=True).endswith("hunter2")
    assert Clip(1, clip.content, plain=True).shown == clip.content


def test_a_guess_is_hidden_but_not_forgotten():
    clip = Clip(1, "Senha@123")
    assert clip.secret and clips.title_of(clip, 50) == "•" * 8
    assert not clips.is_forgotten("Senha@123")
    assert clips.is_forgotten("hunter2", "org.keepassxc.KeePassXC")
