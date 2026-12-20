import datetime

from src.plugins.essential.clock.clock import clock_font_px, format_clock

NOW = datetime.datetime(2026, 12, 20, 13, 18)


def test_one_line_when_there_is_no_date_format():
    assert format_clock(NOW, "%d %H:%M") == "20 13:18"


def test_date_goes_below_the_time():
    assert format_clock(NOW, "%H:%M", "%d/%m") == "13:18\n20/12"


def test_empty_date_format_keeps_one_line():
    assert format_clock(NOW, "%H:%M", "") == "13:18"


def test_each_line_is_title_cased():
    assert format_clock(NOW, "hour", "day") == "Hour\nDay"


def test_font_grows_with_the_button_and_is_capped():
    assert clock_font_px(31) == 11
    assert clock_font_px(39) == 13
    assert clock_font_px(47) == 16
    assert clock_font_px(200) == 16


def test_font_is_never_below_the_minimum():
    assert clock_font_px(0) == 11
