from src.plugins.experimental.now_playing._player_format import (
    button_colours,
    cover_colour,
    estimate_position,
    format_time,
    pick_main,
    pick_window,
    player_name,
    progress_fraction,
    state_text,
    subtitle,
)


def test_format_time_minutes_and_hours():
    assert format_time(0) == "0:00"
    assert format_time(65_000_000) == "1:05"
    assert format_time(3_725_000_000) == "1:02:05"


def test_format_time_handles_missing_and_negative():
    assert format_time(None) == "0:00"
    assert format_time(-5) == "0:00"


def test_progress_fraction_clamps():
    assert progress_fraction(50, 100) == 0.5
    assert progress_fraction(150, 100) == 1.0
    assert progress_fraction(-1, 100) == 0.0


def test_progress_fraction_unknown_length():
    assert progress_fraction(50, 0) == 0.0
    assert progress_fraction(50, None) == 0.0


def test_estimate_position_advances_only_while_playing():
    assert estimate_position(10_000_000, 2.0, True, 60_000_000) == 12_000_000
    assert estimate_position(10_000_000, 2.0, False, 60_000_000) == 10_000_000


def test_estimate_position_caps_at_length():
    assert estimate_position(59_000_000, 5.0, True, 60_000_000) == 60_000_000
    assert estimate_position(59_000_000, 5.0, True, None) == 64_000_000


def test_player_name_from_bus_names():
    assert player_name("org.mpris.MediaPlayer2.firefox.instance_1_92") == "Firefox"
    assert player_name("org.mpris.MediaPlayer2.spotify") == "Spotify"
    assert player_name("org.mpris.MediaPlayer2.io.bassi.Amberol") == "Amberol"
    assert player_name("org.mpris.MediaPlayer2.my-player") == "My player"
    assert player_name("org.mpris.MediaPlayer2.instance3") == ""


FIREFOX = "org.mpris.MediaPlayer2.firefox.instance_1_92"


def test_subtitle_and_state():
    assert subtitle({"artist": "Someone"}, FIREFOX) == "Someone · Firefox"
    assert subtitle({"artist": "Unknown"}, FIREFOX) == "Firefox"
    assert state_text({"status": "Playing", "position": 5}) == "playing"
    paused = {"status": "Paused", "position": 72_000_000}
    assert state_text(paused) == "paused at 1:12"
    assert state_text({"status": "Paused", "position": None}) == "paused"
    assert state_text({"status": "Stopped"}) == "stopped"


def test_pick_main():
    def players(**states):
        return {name: {"status": status} for name, status in states.items()}

    both = players(a="Paused", b="Playing")
    assert pick_main(both, "", []) == "b"
    assert pick_main(both, "a", ["b"]) == "a"  # the user picked it
    assert pick_main(both, "a", []) == "b"  # b has just started
    assert pick_main(players(a="Playing", b="Playing"), "a", ["b"]) == "a"
    assert pick_main(players(a="Paused", c="Paused"), "b", ["b"]) == "a"
    assert pick_main({}, "a", ["a"]) == ""


def test_pick_window():
    windows = [
        {"id": 1, "pid": 5, "app_id": "firefox", "title": "Mail"},
        {"id": 2, "pid": 5, "app_id": "firefox", "title": "A Song - YouTube"},
        {"id": 3, "pid": 9, "app_id": "kitty", "title": "A Song"},
    ]
    assert pick_window(windows, 5, "A song", "Firefox")["id"] == 2
    assert pick_window(windows, 5, "Other", "Firefox")["id"] == 1
    assert pick_window(windows, 77, "A song", "Firefox")["id"] == 2
    assert pick_window(windows, None, "A song", "Spotify") is None


def test_cover_colour():
    orange, grey = bytes((220, 130, 40)), bytes((90, 90, 92))
    assert cover_colour(orange * 6 + grey * 10, 4, 4, 12, 3) == (220, 130, 40)
    assert cover_colour(grey * 16, 4, 4, 12, 3) is None
    # Rows may be longer than their pixels.
    padded = (orange * 2 + b"\xff\xff") * 2
    assert cover_colour(padded, 2, 2, 8, 3) == (220, 130, 40)
    background, text = button_colours((220, 130, 40))
    assert background.startswith("#") and len(background) == len(text) == 7
    assert int(background[1:3], 16) > 200 and int(text[1:3], 16) < 60
