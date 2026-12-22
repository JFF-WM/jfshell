from src.plugins.extra.screen_recorder._windows import app_name, window_cards


def test_app_name():
    assert app_name("org.gnome.Nautilus") == "Nautilus"
    assert app_name("google-chrome") == "Google chrome"
    assert app_name("firefox") == "Firefox"
    assert app_name("") == ""


def test_window_cards():
    cards = window_cards(
        [
            {"id": 3, "app_id": "firefox", "title": "Mail\nbox", "pid": 9},
            {"app_id": "no-id"},
            {"id": 4, "app_id": "nil", "title": "A title"},
            {"id": 5},
        ]
    )
    assert [(c.id, c.name, c.title, c.pid) for c in cards] == [
        ("3", "Firefox", "Mail box", 9),
        ("4", "A title", "A title", None),
        ("5", "Window", "", None),
    ]
    assert window_cards(None) == []
