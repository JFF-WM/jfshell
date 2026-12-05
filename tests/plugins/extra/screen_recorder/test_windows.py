from src.plugins.extra.screen_recorder._windows import (
    NO_WINDOW,
    build_window_choices,
    window_label,
)


def test_choices_start_with_none_that_records_no_window():
    assert build_window_choices([]) == [(NO_WINDOW, None)]
    assert build_window_choices(None) == [(NO_WINDOW, None)]


def test_every_window_is_listed_with_its_id_as_a_string():
    windows = [
        {"id": 3, "app_id": "foot", "title": "build"},
        {"id": 7, "app_id": "firefox", "title": "Docs"},
    ]
    assert build_window_choices(windows) == [
        (NO_WINDOW, None),
        ("foot: build (3)", "3"),
        ("firefox: Docs (7)", "7"),
    ]


def test_a_window_without_an_id_is_left_out():
    windows = [{"app_id": "foot", "title": "x"}, {"id": 1, "title": "y"}]
    assert build_window_choices(windows) == [(NO_WINDOW, None), ("y (1)", "1")]


def test_the_id_tells_two_windows_with_the_same_title_apart():
    a = window_label({"id": 1, "app_id": "foot", "title": "~"})
    b = window_label({"id": 2, "app_id": "foot", "title": "~"})
    assert a != b


def test_label_skips_the_nil_app_id_and_the_empty_title():
    assert window_label({"id": 4, "app_id": "nil", "title": "Docs"}) == "Docs (4)"
    assert window_label({"id": 5, "app_id": "foot", "title": ""}) == "foot (5)"
    assert window_label({"id": 6, "app_id": "nil", "title": ""}) == "window (6)"


def test_label_shortens_a_long_title_and_keeps_it_on_one_line():
    label = window_label({"id": 8, "app_id": "a", "title": "x" * 80 + "\ny"})
    assert "\n" not in label
    assert label.endswith("… (8)")
    assert len(label) < 70
