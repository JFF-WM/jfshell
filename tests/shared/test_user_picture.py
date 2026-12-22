"""Tests: where the picture of the user comes from (user_picture.py)."""

import base64
from unittest.mock import MagicMock

import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gdk", "4.0")
except ValueError:
    pytest.skip("GTK 4 is not installed", allow_module_level=True)

from gi.repository import GdkPixbuf  # noqa: E402

from src.shared import user_picture  # noqa: E402

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@pytest.fixture
def account(monkeypatch):
    """What AccountsService answers; ``asked`` counts the questions."""
    answer = MagicMock(icon="", asked=0)

    def ask(found):
        answer.asked += 1
        found(answer.icon)

    monkeypatch.setattr(user_picture, "ask_accounts_service", ask)
    monkeypatch.setattr(
        user_picture,
        "load",
        lambda path, side: (path.name, side) if path.read_bytes() == PNG else None,
    )
    return answer


def shown(home):
    avatar = MagicMock()
    avatar.get_size.return_value = 40
    avatar.get_scale_factor.return_value = 2
    user_picture.show_on(avatar, home)
    calls = avatar.set_custom_image.call_args_list
    if not calls:
        return None
    name, side = calls[0].args[0]
    assert side == 80  # the pixels of the screen
    return name


def test_the_order(tmp_path, account):
    picture = tmp_path / "account"
    picture.write_bytes(PNG)
    account.icon = str(picture)
    assert shown(tmp_path) == "account"
    (tmp_path / ".face.icon").write_bytes(PNG)
    assert shown(tmp_path) == ".face.icon"
    (tmp_path / ".face").write_bytes(PNG)
    assert shown(tmp_path) == ".face"
    assert account.asked == 1


def test_a_broken_picture_is_skipped(tmp_path, account):
    (tmp_path / ".face").write_bytes(b"not an image")
    (tmp_path / ".face.icon").write_bytes(PNG)
    assert shown(tmp_path) == ".face.icon"


def test_the_initials_stay_without_a_picture(tmp_path, account):
    assert shown(tmp_path) is None
    account.icon = str(tmp_path / "gone")
    assert shown(tmp_path) is None


def test_the_picture_is_made_again_for_another_scale(tmp_path, account):
    (tmp_path / ".face").write_bytes(PNG)
    avatar = MagicMock()
    avatar.get_size.return_value = 40
    avatar.get_scale_factor.return_value = 1
    user_picture.show_on(avatar, tmp_path)
    avatar.get_scale_factor.return_value = 2
    avatar.connect.call_args.args[1]()
    sides = [call.args[0][1] for call in avatar.set_custom_image.call_args_list]
    assert sides == [40, 80]


def test_load(tmp_path):
    good, bad, photo = tmp_path / "good", tmp_path / "bad", tmp_path / "photo"
    good.write_bytes(PNG)
    bad.write_bytes(b"not an image")
    wide = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 300, 200)
    wide.fill(0xFF0000FF)
    wide.savev(str(photo), "png", [], [])
    assert user_picture.load(good, 40).get_width() == 1
    assert user_picture.load(bad, 40) is None
    small = user_picture.load(photo, 40)
    assert (small.get_width(), small.get_height()) == (40, 40)
