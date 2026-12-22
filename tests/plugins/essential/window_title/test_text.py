from src.plugins.essential.window_title._text import clean_app_id, shorten, shown_text


def test_clean_app_id():
    assert clean_app_id(None) == ""
    assert clean_app_id({"app_id": "nil"}) == ""
    assert clean_app_id({"app_id": "kitty"}) == "kitty"


def test_title_or_app_name():
    args = ("My  notes\n", "Text Editor", "org.gnome.TextEditor")
    assert shown_text("title", *args) == "My notes"
    assert shown_text("app", *args) == "Text Editor"


def test_falls_back_to_what_the_window_has():
    assert shown_text("title", "", "", "my-app") == "my app"
    assert shown_text("app", "Only a title", "", "") == "Only a title"
    assert shown_text("title", "", "", "") == ""


def test_shorten():
    assert shorten("abcdef", 6) == "abcdef"
    assert shorten("abc defg", 5) == "abc…"
