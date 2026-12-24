"""The colours of jff as a theme (jff_theme.py)."""

import re
from pathlib import Path

from src.shared import jff_theme
from src.shared.theme_mode import DARK, LIGHT, mode_of

ROOT = Path(__file__).resolve().parents[2]
DARK_COLORS = {
    "base": "#14171f",
    "surface": "#1c1c23",
    "raised": "#2a2b36",
    "border": "#4a4c5c",
    "text": "#f2f2f7",
    "text-dim": "#a3a3b2",
    "accent": "#6b9bf5",
    "on-accent": "#0b1020",
    "success": "#73d98c",
    "warning": "#fac24d",
    "error": "#f07070",
}
LIGHT_COLORS = {**DARK_COLORS, "base": "#e9eaf0", "text": "#1c1c23"}
REPLY = {"mode": "dark", "dark": DARK_COLORS, "light": LIGHT_COLORS}


def variables(css):
    return dict(re.findall(r"--([\w-]+): ([^;]+);", css))


def test_reads_both_palettes():
    theme = jff_theme.read_theme(REPLY)
    assert theme.mode == DARK
    assert theme.palettes == {DARK: DARK_COLORS, LIGHT: LIGHT_COLORS}
    assert jff_theme.read_theme({**REPLY, "mode": "light"}).mode == LIGHT


def test_nothing_from_an_older_jff_or_a_broken_reply():
    assert jff_theme.read_theme(None) is None
    assert jff_theme.read_theme({"mode": "dark"}) is None
    broken = {**DARK_COLORS, "accent": "red; } * { color: red"}
    assert jff_theme.read_theme({**REPLY, "dark": broken}) is None
    missing = {k: v for k, v in DARK_COLORS.items() if k != "error"}
    assert jff_theme.read_theme({**REPLY, "light": missing}) is None


def test_the_css_follows_the_mode():
    theme = jff_theme.read_theme(REPLY)
    dark = jff_theme.css_of(theme, DARK)
    assert variables(dark)["theme-status-accent"] == "#6b9bf5"
    assert variables(dark)["theme-fg-on-accent"] == "#0b1020"
    assert mode_of(dark) == DARK
    assert mode_of(jff_theme.css_of(theme, LIGHT)) == LIGHT


def test_colours_that_are_the_same_keep_all_their_variables():
    same = dict.fromkeys(DARK_COLORS, "#111111")
    theme = jff_theme.read_theme({"dark": same, "light": same})
    found = variables(jff_theme.css_of(theme, DARK))
    assert found["theme-status-accent"] == found["main-text"] == "#111111"
    normal = jff_theme.css_of(jff_theme.read_theme(REPLY), DARK)
    assert set(found) == set(variables(normal))


def test_no_colour_of_a_theme_is_left_over():
    """Each colour variable that JFShell uses is one that jff's theme sets."""
    ours = variables(jff_theme.css_of(jff_theme.read_theme(REPLY), DARK))
    used = set()
    for path in (ROOT / "src").rglob("*.css"):
        used |= set(re.findall(r"var\(--([\w-]+)", path.read_text()))
    themed = set()
    for path in (ROOT / "resources/themes/css").glob("*.css"):
        themed |= set(re.findall(r"^\s*--([\w-]+):", path.read_text(), re.M))
    kept = re.compile(r"radius|shadow|font|opacity|padding|anim|line-height")
    left = {name for name in used & themed - set(ours) if not kept.search(name)}
    assert left == set()


def test_mix():
    assert jff_theme.mix("#000000", "#ffffff", 0.5) == "#808080"
    assert jff_theme.see_through("#112233", 0.2) == "#11223333"
