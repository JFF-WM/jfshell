"""Tests: what the install window says about a Flathub app."""

from datetime import datetime

from src.plugins.extra.app_launcher._store_info import (
    Progress,
    accesses,
    age_words,
    count_words,
    is_verified,
    paragraphs,
    screenshots,
    size_words,
)


def _texts(**permissions):
    return [access.text for access in accesses(permissions)]


def test_sensitive_access_comes_first():
    found = accesses(
        {
            "shared": ["network", "ipc"],
            "sockets": ["x11", "wayland", "pulseaudio", "fallback-x11"],
            "devices": ["all"],
            "filesystems": ["xdg-config/gtk-3.0:ro", "xdg-download", "xdg-music:ro"],
            "session-bus": {"talk": ["org.gtk.vfs.*"]},
        }
    )
    assert [(a.text, a.sensitive) for a in found] == [
        ("Use the camera and every other device", True),
        ("Read and change Downloads, Music", False),
        ("Use the internet", False),
        ("Play sound and use the microphone", False),
        ("Not your other files", False),
    ]


def test_access_to_files():
    assert _texts(filesystems=["host:ro"]) == ["Read all your files"]
    assert _texts(filesystems=["home", "xdg-music"]) == [
        "Read and change all your files"
    ]
    assert _texts() == ["Not your files"]
    assert _texts(filesystems=["!host"]) == ["Not your files"]
    assert accesses(None) == []


def test_ways_out_of_the_sandbox():
    found = accesses(
        {
            "sockets": ["x11", "session-bus"],
            "session-bus": {"talk": ["org.freedesktop.Flatpak"]},
        }
    )
    assert [a.sensitive for a in found] == [True, True, True, False]
    assert found[0].text == "Run commands outside its sandbox"


def test_description_keeps_paragraphs_and_lists():
    html = "<p>One\n  <em>two</em> &amp; three</p><ul><li>First</li><li></li></ul>End"
    assert paragraphs(html) == ["One two & three", "•  First", "End"]
    assert paragraphs(None) == []


def test_words_for_numbers():
    assert size_words(132554538) == "133 MB"
    assert size_words(2_340_000_000) == "2.3 GB"
    assert size_words(None) == ""
    assert count_words(4212345) == "4.2 M"
    assert count_words(980) == "980"
    now = datetime(2026, 12, 22, 12)
    assert age_words(str(int(datetime(2026, 12, 19).timestamp())), now) == "3 days ago"
    assert age_words(int(datetime(2025, 12, 1).timestamp()), now) == "1 year ago"
    assert age_words(None, now) == ""


def test_verified_and_pictures():
    key = "flathub::verification::verified"
    assert is_verified({"metadata": {key: True}})
    assert is_verified({"metadata": {key: "true"}})
    assert not is_verified({"metadata": None})
    sizes = [{"width": str(w), "src": f"{w}.png"} for w in (1504, 224, 624)]
    (shot,) = screenshots({"screenshots": [{"sizes": sizes}, {"sizes": []}]})
    assert shot == ("224.png", "1504.png")


def test_progress_over_the_steps():
    progress = Progress()
    progress.feed("Looking for matches…\r\nRequired runtime for a/x86_64/1 found\r\n")
    assert progress.fraction is None
    bar = "\x1b[2m████\x1b[22m"
    progress.feed(f"\x1b[6n\rInstalling 1/2… {bar}      80%  16.4\xa0MB/s")
    assert progress.fraction == 0.4
    progress.feed(f"\rInstalling 2/2… {bar} 5")
    progress.feed("0%  1 MB/s  00:01")
    assert progress.fraction == 0.75
    progress.feed(f"\rInstalling… {bar} 10%")
    assert progress.fraction == 0.75


def test_the_reason_of_a_failure():
    progress = Progress()
    progress.feed("\x1b[31m\x1b[1merror: \x1b[22m\x1b[0mNothing matches x\r\n")
    assert progress.error == "Nothing matches x"
