"""Tests: light and dark themes (theme_mode.py)."""

from pathlib import Path

from src.shared.theme_mode import (
    DARK,
    FALLBACK,
    LIGHT,
    find_themes,
    mode_of,
    modes_of,
    theme_for,
)

THEMES = Path(__file__).resolve().parents[2] / "resources" / "themes" / "css"
MODES = {"alpha": DARK, "nordic": DARK, "adwaita": DARK, "os-light": LIGHT}
MODES["adwaita-light"] = LIGHT


def test_the_themes_of_jfshell():
    modes = modes_of(find_themes([THEMES]))
    light = {name for name, mode in modes.items() if mode == LIGHT}
    assert light == {"adwaita-light", "os-light"}
    assert all(modes[name] == mode for mode, name in FALLBACK.items())


def test_mode_of():
    assert mode_of(":root { --main-text: #222; }") == LIGHT
    assert mode_of(":root { --main-text: rgba(250, 250, 250, 0.9) }") == DARK
    assert mode_of(":root { --a: #111; --main-text: var(--b); --b: var(--a); }") == LIGHT
    assert mode_of("/* --main-text: #000; */ window { }") == DARK
    assert mode_of(":root { --main-text: var(--main-text); }") == DARK


def test_the_users_copy_of_a_theme_wins(tmp_path):
    (tmp_path / "os-light.css").write_text(":root { --main-text: #fff; }")
    (tmp_path / "mine.css").write_text(":root { --main-text: #000; }")
    themes = find_themes([tmp_path, THEMES, tmp_path / "gone"])
    assert themes["os-light"].parent == tmp_path
    assert themes["adwaita"].parent == THEMES
    assert modes_of(themes)["mine"] == LIGHT


def test_theme_for():
    chosen = {"default": "nordic", "dark": "alpha", "light": "os-light"}
    assert theme_for(DARK, chosen, MODES) == "alpha"
    assert theme_for(LIGHT, chosen, MODES) == "os-light"
    assert theme_for(DARK, {"default": "nordic"}, MODES) == "nordic"
    assert theme_for(LIGHT, {"default": "nordic"}, MODES) == "adwaita-light"
    assert theme_for(DARK, {"dark": "gone"}, MODES) == "adwaita"
    assert theme_for(LIGHT, {"light": "alpha"}, MODES) == "adwaita-light"
    assert theme_for(LIGHT, None, {"mine": LIGHT}) == "mine"
    assert theme_for(LIGHT, None, {"alpha": DARK}) == ""
