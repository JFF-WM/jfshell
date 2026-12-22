import os

import pytest

from src.plugins.experimental.notes._notes_images import ImageStore


def test_add_remove_and_prune(tmp_path):
    source = tmp_path / "Photo.PNG"
    source.write_bytes(b"data")
    store = ImageStore(tmp_path / "images")
    store.prune([])

    first = store.add(str(source))
    second = store.add(str(source))
    assert first != second and first.endswith(".png")
    assert source.exists()

    store.prune([first])
    assert os.listdir(store.directory) == [first]
    store.remove([first, "missing.png"])
    assert os.listdir(store.directory) == []


def test_rejects_other_files(tmp_path):
    with pytest.raises(ValueError):
        ImageStore(tmp_path).add("notes.txt")
