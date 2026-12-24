import pytest

from src.shared import cover_store
from src.shared.cover_store import CoverStore

PLAYER = "org.mpris.MediaPlayer2.firefox.instance_1_41"


@pytest.fixture
def store(tmp_path):
    return CoverStore(tmp_path / "covers")


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "um vídeo 1.png"
    path.write_bytes(b"first")
    return path


def read(address):
    from urllib.parse import unquote, urlsplit

    return open(unquote(urlsplit(address).path), "rb").read()


def test_the_copy_outlives_the_picture_and_the_panel(store, picture):
    address = store.address(PLAYER, picture.as_uri())
    assert address != picture.as_uri() and read(address) == b"first"
    picture.unlink()
    assert store.address(PLAYER, picture.as_uri()) == address
    assert CoverStore(store.folder).address(PLAYER, picture.as_uri()) == address


def test_a_new_picture_in_the_same_file_has_a_new_address(store, picture):
    old = store.address(PLAYER, picture.as_uri())
    assert store.address(PLAYER, picture.as_uri()) == old
    picture.write_bytes(b"the second")
    new = store.address(PLAYER, picture.as_uri())
    assert new != old and read(new) == b"the second"
    assert len(list(store.folder.iterdir())) == 1


def test_another_picture_does_not_get_the_copy(store, picture):
    store.address(PLAYER, picture.as_uri())
    gone = picture.with_name("2.png").as_uri()
    assert store.address(PLAYER, gone) == gone


@pytest.mark.parametrize("address", ["", "https://i.scdn.co/image/ab", "data:,a"])
def test_only_files_are_copied(store, address):
    assert store.address(PLAYER, address) == address
    assert not store.folder.exists()


def test_few_are_kept(store, picture, monkeypatch):
    monkeypatch.setattr(cover_store, "COPIES_KEPT", 3)
    for number in range(6):
        store.address(str(number), picture.as_uri())
    assert len(list(store.folder.iterdir())) == 3


def test_a_link_in_its_place_is_not_used(tmp_path, picture):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "covers").symlink_to(tmp_path / "elsewhere")
    store = CoverStore(tmp_path / "covers")
    assert store.address(PLAYER, picture.as_uri()) == picture.as_uri()
    assert list((tmp_path / "elsewhere").iterdir()) == []
