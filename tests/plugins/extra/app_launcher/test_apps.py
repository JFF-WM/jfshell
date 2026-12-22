"""Tests: what the launcher finds and shows (_apps.py)."""

from src.plugins.extra.app_launcher._apps import (
    ago_text,
    by_name,
    dock_desktop_id,
    first_pins,
    new_hits,
    recent_apps,
    search,
)


class App:
    def __init__(self, app_id, name, generic="", keywords=()):
        self.id, self.name = f"{app_id}.desktop", name
        self.generic, self.keywords = generic, list(keywords)

    def get_id(self):
        return self.id

    def get_name(self):
        return self.name

    def get_generic_name(self):
        return self.generic

    def get_keywords(self):
        return self.keywords


APPS = [
    App("google-chrome", "Google Chrome", "Web Browser", ["Internet"]),
    App("google-chrome-beta", "Google Chrome (beta)", "Web Browser"),
    App("chromium", "Chromium", "Web Browser"),
    App("firefox", "Firefox", "Web Browser", ["Internet", "WWW"]),
    App("firewall-config", "Firewall", "", ["network"]),
    App("org.gnome.Calculator", "Cálculo", "", ["calculator", "math"]),
    App("studio", "Android Studio"),
    App("com.example.fish", "Terminal", "Shell"),
]
BY_ID = {app.get_id(): app for app in APPS}


def names(query, recent=()):
    return [app.get_name() for app in search(query, APPS, recent)]


def test_the_best_match_comes_first():
    assert names("firefox") == ["Firefox"]
    assert names("fire") == ["Firefox", "Firewall"]
    assert names("fire", ["firewall-config.desktop"])[0] == "Firewall"
    # A name beats what the app only says about itself, whatever was used last.
    assert names("chrom", ["google-chrome.desktop"])[0] == "Chromium"


def test_ways_to_find_an_app():
    assert names("studio") == names("as") == names("and stu") == ["Android Studio"]
    assert names("calculo") == names("CÁLC") == names("math") == ["Cálculo"]
    assert set(names("browser")) == {
        "Google Chrome",
        "Google Chrome (beta)",
        "Chromium",
        "Firefox",
    }
    assert names("example.fish") == ["Terminal"]
    assert names("frfx") == ["Firefox"]  # letters left out


def test_nothing_found():
    assert names("zzzz") == names("") == names("   ") == []


def test_pins_start_with_the_dock():
    dock = [
        {"cmd": "gtk-launch firefox", "id": "Firefox"},
        {"desktop_file": "studio.desktop"},
        {"app_id": "chromium", "cmd": "/usr/bin/chromium --flag"},
        {"cmd": "gtk-launch gone"},
        {"cmd": "gtk-launch firefox.desktop"},
        "junk",
    ]
    ids = ["firefox.desktop", "studio.desktop", "chromium.desktop"]
    assert first_pins(dock, BY_ID, 10) == ids
    assert first_pins({"a": dock[0]}, BY_ID, 10) == ids[:1]
    assert first_pins(dock, BY_ID, 2) == ids[:2]
    assert first_pins(None, BY_ID, 2) == []
    assert dock_desktop_id({"cmd": "sh -c 'broken"}) == ""


def test_recent_apps_leave_out_the_pinned_ones():
    recent = ["gone.desktop", "firefox.desktop", "studio.desktop", "chromium.desktop"]
    found = recent_apps(recent, BY_ID, ["studio.desktop"], 5)
    assert [app.get_name() for app in found] == ["Firefox", "Chromium"]
    assert len(recent_apps(recent, BY_ID, [], 1)) == 1


def test_by_name_ignores_accents_and_case():
    assert [app.get_name() for app in by_name(APPS)][:3] == [
        "Android Studio",
        "Cálculo",
        "Chromium",
    ]


def test_ago_text():
    now = 1_000_000.0
    assert ago_text(None, now) == ""
    assert ago_text(now - 20, now) == "opened just now"
    assert ago_text(now - 600, now) == "opened 10 min ago"
    assert ago_text(now - 7300, now) == "opened 2 h ago"
    assert ago_text(now - 100_000, now) == "opened yesterday"
    assert ago_text(now - 300_000, now) == "opened 3 days ago"


def test_flathub_only_adds_what_is_missing():
    hits = [{"app_id": "Firefox"}, {"app_id": "org.x.New"}, {"name": "no id"}]
    hits.append({"app_id": "org.x.Other"})
    assert new_hits(hits, BY_ID, 1) == [{"app_id": "org.x.New"}]
    assert len(new_hits(hits, BY_ID, 9)) == 2
