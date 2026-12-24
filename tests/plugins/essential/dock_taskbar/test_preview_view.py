"""Where the windows of a tiled container go in its thumbnail."""

from src.plugins.essential.dock_taskbar._model import tile_places
from src.plugins.essential.dock_taskbar._preview_view import fit


def win(wid, *box):
    return {"id": wid, "geometry": dict(zip(("x", "y", "width", "height"), box))}


def test_side_by_side():
    views = [win(1, 0, 0, 800, 600), win(2, 800, 0, 400, 600)]
    size, places = tile_places(views, (600, 400), gap=6)
    assert size == (600, 300)
    assert places == {1: (0, 0, 397, 300), 2: (403, 0, 197, 300)}


def test_a_grid_away_from_the_origin():
    views = [
        win(1, 100, 50, 500, 500),
        win(2, 600, 50, 500, 250),
        win(3, 600, 300, 500, 250),
    ]
    size, places = tile_places(views, (200, 200), gap=4)
    assert size == (200, 100)
    assert places[2] == (102, 0, 98, 48)
    assert places[3] == (102, 52, 98, 48)


def test_tabs_are_not_tiles():
    same = (0, 0, 800, 600)
    assert tile_places([win(1, *same), win(2, *same)], (400, 300)) is None


def test_overlapping_or_unknown_places_are_not_tiles():
    assert tile_places([win(1, 0, 0, 80, 60), win(2, 40, 0, 80, 60)], (9, 9)) is None
    assert tile_places([win(1, 0, 0, 80, 60), {"id": 2}], (400, 300)) is None
    assert tile_places([win(1, 0, 0, 80, 60)], (400, 300)) is None


def test_fit():
    assert fit((1600, 900), (320, 320)) == (320, 180)
    assert fit((1600, 900), (90, 90), cover=True) == (160, 90)
