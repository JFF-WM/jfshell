from src.plugins.extra.wayaudio._levels import (
    MAX_PERCENT,
    boost_class,
    boost_css,
    chip_rows,
    hidden_text,
)


def test_only_levels_above_100_are_boosted():
    assert boost_class(0) == boost_class(100) == ""
    assert boost_class(101) == "boost-101"


def test_every_boosted_level_has_a_rule():
    rules = boost_css("#ee9a3a").splitlines()
    assert len(rules) == MAX_PERCENT - 100
    assert "scale.boost-125 " in rules[24]
    assert "transparent 80.00%, #ee9a3a 80.00%" in rules[24]


def test_hidden_text():
    assert hidden_text(1, False) == "1 hidden app"
    assert hidden_text(2, False) == "2 hidden apps"
    assert hidden_text(2, True) == "Showing 2 hidden apps"


def test_chips_fill_rows_in_order():
    assert chip_rows([], 24, 60) == []
    assert chip_rows(["a" * 12, "b" * 40, "c" * 24], 24, 60) == [[0, 1], [2]]
    assert chip_rows(["a" * 90], 24, 10) == [[0]]
