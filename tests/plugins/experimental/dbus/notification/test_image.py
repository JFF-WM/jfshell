"""Tests: the picture that a notification brings (_image.py)."""

from types import SimpleNamespace

from src.plugins.experimental.dbus.notification._image import hinted_image


def test_file_of_notify_send(tmp_path):
    picture = tmp_path / "Screenshot from 2026-12-22 #1 100%.png"
    picture.write_bytes(b"x")
    assert hinted_image({"image-path": str(picture)}) == str(picture)
    # As it arrives over D-Bus, and with the older name.
    assert hinted_image({"image-path": SimpleNamespace(value=str(picture))}) == str(
        picture
    )
    assert hinted_image({"image_path": str(picture)}) == str(picture)
    assert hinted_image({"image-path": picture.as_uri()}) == str(picture)


def test_deleted_file_and_no_hint(tmp_path):
    assert hinted_image({"image-path": str(tmp_path / "gone.png")}) == ""
    assert hinted_image({}) == ""
    assert hinted_image(None) == ""


def test_icon_name():
    assert hinted_image({"image-path": "mail-unread"}) == "mail-unread"
