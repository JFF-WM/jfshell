"""Tests: pictures of the last recordings (_recents.py)."""

from types import SimpleNamespace

from src.plugins.extra.screen_recorder._recents import read_recents


def tools(calls, picture=b"jpg", length="12.5\n"):
    def run(command, **_):
        calls.append(command[0])
        if command[0] == "ffmpeg" and picture:
            with open(command[-1], "wb") as file:
                file.write(picture)
        return SimpleNamespace(stdout=length)

    return run


def test_a_picture_is_made_once_and_dropped_with_its_recording(tmp_path):
    folder, cache = tmp_path / "videos", tmp_path / "cache"
    folder.mkdir()
    video = folder / "jfshell-recording-1.mp4"
    video.write_bytes(b"video")
    calls = []

    def read():
        return read_recents(
            str(folder), cache=str(cache), run=tools(calls), which=lambda name: name
        )

    (first,) = read()
    assert (first.path, first.seconds) == (str(video), 12.5)
    assert first.picture and len(list(cache.iterdir())) == 1
    assert read() == [first]
    assert calls.count("ffmpeg") == 1
    video.unlink()
    assert read() == []
    assert list(cache.iterdir()) == []


def test_a_broken_recording_is_still_listed(tmp_path):
    (tmp_path / "jfshell-recording-1.mp4").write_bytes(b"x")
    for run, which in (
        (tools([], picture=b"", length="N/A"), lambda name: name),
        (None, lambda name: None),
    ):
        (recent,) = read_recents(
            str(tmp_path), cache=str(tmp_path / "c"), run=run, which=which
        )
        assert recent.picture is None and recent.seconds is None
