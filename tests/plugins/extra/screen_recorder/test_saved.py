from types import SimpleNamespace

from src.plugins.extra.screen_recorder._saved import (
    SavedNotifier,
    body,
    folder_of,
    open_folder,
)


def test_the_folder_is_a_plain_path_with_its_letters():
    assert folder_of(["/home/a/Vídeos/x.mp4"]) == "/home/a/Vídeos"


def test_xdg_open_gets_the_path_as_one_argument():
    calls = []

    def spawn(command, **_):
        calls.append(command)
        return SimpleNamespace(wait=lambda: 0)

    open_folder("/home/a/it's Vídeos", spawn)
    assert calls == [["xdg-open", "/home/a/it's Vídeos"]]


def test_the_body_names_every_file():
    text = body(["/v/a.mp4", "/v/b.mp4"])
    assert "/v/a.mp4" in text and "/v/b.mp4" in text


def test_a_closed_notification_is_forgotten():
    notifier = SavedNotifier(None)
    notifier.folders[4] = "/v"
    notifier.on_closed(*[None] * 5, SimpleNamespace(unpack=lambda: (4, 2)))
    assert notifier.folders == {}
