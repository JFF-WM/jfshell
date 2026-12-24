"""What the card of a new notification says and offers."""

import pytest

from src.plugins.experimental.dbus.notification import _popup_view as view


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "Screenshot 1.png"
    path.write_bytes(b"x")
    return str(path)


def keys(notification):
    return [action.label for action in view.actions_of(notification)]


def test_a_saved_picture_can_be_opened_and_copied(picture):
    assert keys({"body": f"{picture}\nCopied."}) == ["Open", "Copy", "Folder"]


def test_other_files_only_show_their_folder(tmp_path):
    path = tmp_path / "setup.sh"
    path.write_text("x")
    assert keys({"body": str(path)}) == ["Folder"]


def test_the_buttons_of_the_app_win(picture):
    actions = ["default", "Open", "done", "Done"]
    assert keys({"body": picture, "actions": actions}) == ["Done"]


def test_no_buttons_without_a_file():
    assert keys({"body": "hi"}) == []


def test_the_path_becomes_the_name(picture):
    assert view.text_of({"body": f"{picture}\nCopied."}) == "Screenshot 1.png\nCopied."


def test_sender(picture):
    assert view.sender_of({"app_name": "notify-send"}) == ""
    assert view.sender_of({"app_name": "firefox"}) == "Firefox"
    saved = {"app_name": "jff", "summary": "Screenshot saved", "body": picture}
    assert view.sender_of(saved) == "Screenshot"


@pytest.mark.parametrize(
    "size, height", [((1600, 900), 180), ((400, 160), 128), ((900, 40), 90)]
)
def test_picture_height(size, height):
    assert view.picture_height(320, size) == height
