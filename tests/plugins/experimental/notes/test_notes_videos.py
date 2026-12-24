import shutil
import subprocess

import pytest

from src.plugins.experimental.notes._notes_images import ImageStore
from src.plugins.experimental.notes._notes_videos import (
    Video,
    VideoPictures,
    is_video,
    read_video,
)


def test_is_video():
    assert is_video("a.MP4") and is_video("/x/b.webm")
    assert not is_video("a.png") and not is_video("mp4")


def test_a_recording_moves_and_a_file_is_copied(tmp_path):
    store = ImageStore(tmp_path / "store")
    source = tmp_path / "a.mp4"
    source.write_bytes(b"video")
    kept = store.add(str(source))
    assert source.exists() and kept.endswith(".mp4")
    moved = store.add(str(source), move=True)
    assert not source.exists()
    assert open(store.path(moved), "rb").read() == b"video"


def test_nothing_half_done_stays(tmp_path, monkeypatch):
    store = ImageStore(tmp_path / "store")

    def full(_source, target):
        open(target, "wb").close()
        raise OSError("No space left on device")

    monkeypatch.setattr(shutil, "copyfile", full)
    with pytest.raises(OSError):
        store.add("a.mp4")
    assert list((tmp_path / "store").iterdir()) == []


def test_each_video_is_read_once(tmp_path, monkeypatch):
    from src.plugins.experimental.notes import _notes_videos as module

    monkeypatch.setattr(module, "read_video", lambda *_: Video("p.jpg", 7.0))
    jobs, news = [], []
    pictures = VideoPictures(
        str(tmp_path),
        lambda name: name,
        lambda job, *args: jobs.append((job, args)),
        lambda job, *args: job(*args),
        lambda: news.append(1),
    )
    assert pictures.get("a.mp4") == pictures.get("a.mp4") == Video()
    ((job, args),) = jobs
    job(*args)
    assert pictures.get("a.mp4") == Video("p.jpg", 7.0)
    assert news == [1] and len(jobs) == 1


def test_a_broken_video_has_no_picture(tmp_path):
    path = tmp_path / "a.mp4"
    path.write_bytes(b"no video")
    assert read_video(str(path), str(tmp_path / "p" / "a.jpg")) == Video()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_picture_and_length(tmp_path):
    path, picture = str(tmp_path / "a.mp4"), str(tmp_path / "p" / "a.jpg")
    command = "ffmpeg -v error -f lavfi -i testsrc=size=64x48:rate=5 -t 2".split()
    if subprocess.run([*command, path]).returncode:
        pytest.skip("this ffmpeg makes no such video")
    video = read_video(path, picture)
    assert video.picture == picture and round(video.seconds) == 2
