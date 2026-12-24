"""Tests: what the live spot shows, and when it changes (_model.py)."""

from datetime import datetime

from src.plugins.essential.live_spot import _model as model


def thing(key, kind):
    return model.Item(key=key, kind=kind, icon="i", title=key)


MEDIA = thing("media:a", model.MEDIA)
REMINDER = thing("note:1:5", model.REMINDER)
RECORDING = thing("recording", model.RECORDING)
WEATHER = thing("idle", model.IDLE)


def shown(chooser, items, now=0.0):
    order, index = chooser.choose(items, now)
    return order[index].key if index >= 0 else None


def test_nothing_to_show():
    assert model.Chooser().choose([], 0) == ([], -1)


def test_the_weather_gives_way_to_anything_and_comes_back():
    chooser = model.Chooser()
    assert shown(chooser, [WEATHER]) == "idle"
    assert shown(chooser, [WEATHER, MEDIA]) == "media:a"
    assert shown(chooser, [WEATHER]) == "idle"


def test_only_something_as_urgent_takes_the_place():
    chooser = model.Chooser()
    shown(chooser, [MEDIA])
    assert shown(chooser, [MEDIA, REMINDER]) == "note:1:5"
    assert shown(chooser, [MEDIA, REMINDER, RECORDING]) == "recording"
    # Another player starts: the recording stays.
    assert shown(chooser, [thing("media:b", model.MEDIA), RECORDING]) == "recording"


def test_the_wheel_stays_until_something_new():
    chooser = model.Chooser()
    order, _ = chooser.choose([MEDIA, REMINDER], 0)
    chooser.step(order, 1, 0)
    assert shown(chooser, [MEDIA, REMINDER], 500) == "media:a"
    assert shown(chooser, [MEDIA, REMINDER, RECORDING], 501) == "recording"


def test_the_wheel_stops_at_both_ends():
    chooser = model.Chooser()
    order, _ = chooser.choose([MEDIA, REMINDER], 0)
    chooser.step(order, -1, 0)
    assert chooser.shown == "note:1:5"
    chooser.step(order, 5, 0)
    assert chooser.shown == "media:a"


def test_the_weather_is_a_glance_while_something_goes_on():
    chooser = model.Chooser()
    order, _ = chooser.choose([MEDIA, WEATHER], 0)
    chooser.step(order, 1, 10)
    assert shown(chooser, [MEDIA, WEATHER], 20) == "idle"
    assert shown(chooser, [MEDIA, WEATHER], 26) == "media:a"


def test_hidden_until_it_is_over():
    chooser = model.Chooser()
    shown(chooser, [MEDIA, WEATHER])
    chooser.hide("media:a")
    assert shown(chooser, [MEDIA, WEATHER]) == "idle"
    shown(chooser, [WEATHER])
    assert shown(chooser, [MEDIA, WEATHER]) == "media:a"


def test_media_words_and_place():
    data = {
        "title": "Song",
        "artist": "Unknown",
        "status": "Playing",
        "length": 200_000_000,
        "position": 100_000_000,
        "can_next": True,
    }
    item = model.media_item("p", "Firefox", data, 2.0)
    assert item.detail == "Firefox · 1:42 / 3:20"
    assert item.progress == 0.51
    assert [a.name for a in item.actions] == ["play_pause", "next"]
    paused = model.media_item("p", "Firefox", {**data, "status": "Paused"}, 60)
    assert paused.detail == "Firefox · 1:40 / 3:20"


def test_a_stream_has_no_place():
    item = model.media_item(
        "p", "mpv", {"title": "Radio", "status": "Playing", "length": 0, "position": 5}, 0
    )
    assert (item.detail, item.progress) == ("mpv", None)


def test_reminder_words():
    at = datetime(2026, 12, 22, 15, 0).timestamp()
    item = model.reminder_item(7, "Call", int(at), at - 12 * 60)
    assert item.detail == "in 12 min · 15:00"
    assert item.key == f"note:7:{int(at)}"
    assert model.wait_words(20) == "in less than a minute"


def test_sky():
    now = datetime(2026, 12, 22, 14, 0)
    later = datetime(2026, 12, 22, 17, 0)
    assert model.sky_words("Partly cloudy", later, now) == "rain at 17:00"
    assert model.sky_words("Light rain", later, now, "lightrain") == "light rain"
    assert model.sky_words("Fair", None, now) == "fair"
    assert model.weather_icon("heavyrainandthunder") == "tabler-cloud-storm-symbolic"
    assert model.weather_icon("clearsky_night") == "tabler-moon-symbolic"
    assert model.weather_icon("fair_day") == "tabler-sun-symbolic"


def test_who_listens():
    sources = {
        1: {"monitor": False, "muted": True},
        2: {"monitor": True, "muted": False},
    }

    def stream(app, source=1, pid=10, binary="", paused=False):
        return dict(app=app, source=source, pid=pid, binary=binary, paused=paused)

    found = model.listeners(
        [
            stream("Firefox"),
            stream("Firefox", pid=11),
            stream("OBS", source=2),
            stream("Zoom", paused=True),
            stream("EasyEffects"),
            stream("Bot"),
            stream("parec", pid=99),
            stream("", binary="discord", pid=12),
        ],
        sources,
        ["bot"],
        own=[99],
    )
    assert [(f.app, f.muted) for f in found] == [("Firefox", True), ("discord", True)]
