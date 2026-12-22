"""Tests: the files that a notification brings (_files.py)."""

from types import SimpleNamespace

from src.plugins.experimental.dbus.notification._files import (
    file_in_text,
    hinted_image,
    target_of,
)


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


def test_path_with_spaces_in_the_text(tmp_path):
    shot = tmp_path / "Screenshot from 2026-12-22 07-22-04.png"
    shot.write_bytes(b"x")
    for text in (
        f"{shot}\nCopied to the clipboard.",
        f"Saved to {shot}.",
        f"Saved as '{shot}' and copied",
        shot.as_uri(),
    ):
        assert file_in_text(text) == str(shot), text


def test_text_without_an_existing_file(tmp_path):
    assert file_in_text(f"{tmp_path}/gone.png") == ""
    assert file_in_text(f"Folder {tmp_path}") == ""
    assert file_in_text("either/or, 1/2, https://example.org/etc/hosts /") == ""
    assert file_in_text(None) == ""


def test_only_media_is_opened_itself():
    assert target_of("/home/me/a.png") == "/home/me/a.png"
    assert target_of("/home/me/a b.mp4") == "/home/me/a b.mp4"
    assert target_of("/home/me/paper.pdf") == "/home/me/paper.pdf"
    for name in ("run.sh", "app.desktop", "file.zip", "noextension"):
        assert target_of(f"/home/me/{name}") == "/home/me"
