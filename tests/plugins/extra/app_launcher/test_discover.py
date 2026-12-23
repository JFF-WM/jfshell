"""Tests: the lists of Flathub the launcher shows."""

import colorsys
import json
import time

from src.plugins.extra.app_launcher._discover import (
    DEFAULT_COLOUR,
    FRESH_SECONDS,
    Discover,
    card_colour,
    clean_hits,
)

WHITE, CLEAR = (255, 255, 255, 255), (255, 0, 0, 0)


def _hue(colour):
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    hue, lightness, _ = colorsys.rgb_to_hls(*parts)
    return round(hue * 360), lightness


def test_the_colour_of_a_card_is_the_one_of_the_icon_but_dark():
    blue = [(60, 110, 240, 255)] * 60 + [WHITE] * 30 + [(240, 60, 60, 255)] * 10
    hue, lightness = _hue(card_colour(blue))
    assert 210 <= hue <= 230
    assert lightness < 0.4


def test_an_icon_without_colour_gives_the_default():
    grey = (128, 128, 128, 255)
    assert card_colour([grey, WHITE, (0, 0, 0, 255), CLEAR] * 20) == DEFAULT_COLOUR
    assert card_colour([]) == DEFAULT_COLOUR


def test_hits_are_reduced_to_what_is_shown():
    hits = [
        {"app_id": "a.b.C", "name": "C", "summary": None, "verification_verified": True},
        {"name": "no id"},
        {"app_id": "a.b.D", "verification_verified": "x"},
        None,
    ]
    first, second = clean_hits(hits)
    assert (first["name"], first["summary"], first["verified"]) == ("C", "", True)
    assert (second["name"], second["verified"]) == ("a.b.D", False)
    assert clean_hits(None) == []


def test_a_saved_list_gets_old(tmp_path):
    discover = Discover(None, str(tmp_path))
    assert discover.saved("trending") == ([], False)
    path = tmp_path / "trending.json"
    path.write_text(json.dumps({"time": time.time(), "hits": [{"app_id": "a"}]}))
    assert discover.saved("trending") == ([{"app_id": "a"}], True)
    old = time.time() - FRESH_SECONDS - 1
    path.write_text(json.dumps({"time": old, "hits": [{"app_id": "a"}]}))
    assert discover.saved("trending") == ([{"app_id": "a"}], False)
    path.write_text("broken")
    assert discover.saved("trending") == ([], False)
