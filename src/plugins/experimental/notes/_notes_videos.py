"""A picture and the length of the videos in notes, made with ffmpeg."""

import os
import shutil
import subprocess
from typing import Callable, Dict, Iterable, NamedTuple, Optional

from src.plugins.extra.screen_recorder._recents import draw_picture, read_length

EXTENSIONS = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi")
PICTURE_WIDTH = 720


class Video(NamedTuple):
    """``picture`` and ``seconds`` are None when they can't be read."""

    picture: Optional[str] = None
    seconds: Optional[float] = None


def is_video(name: str) -> bool:
    return name.lower().endswith(EXTENSIONS)


def read_video(path: str, picture: str) -> Video:
    """Slow: not for the GTK thread."""
    drawn = picture if os.path.exists(picture) else None
    seconds = None
    try:
        if drawn is None and shutil.which("ffmpeg"):
            drawn = draw_picture(path, picture, subprocess.run, PICTURE_WIDTH)
        if shutil.which("ffprobe"):
            seconds = read_length(path, subprocess.run)
    except (OSError, subprocess.SubprocessError):
        pass
    return Video(drawn, seconds)


class VideoPictures:
    """What to show of each video; read once, in the background.

    Args:
        folder: Where the pictures are kept.
        path_of: The file of a video.
        run: Runs a function in another thread.
        finish: Runs a function in the GTK thread.
        on_read: Called in the GTK thread when there is more to show.
    """

    def __init__(
        self,
        folder: str,
        path_of: Callable[[str], str],
        run: Callable,
        finish: Callable,
        on_read: Callable[[], None],
    ):
        self._folder = folder
        self._path_of = path_of
        self._run, self._finish, self._on_read = run, finish, on_read
        self._videos: Dict[str, Video] = {}
        self._reading = set()

    def get(self, name: str) -> Video:
        """An empty one until it is read."""
        if name not in self._videos and name not in self._reading:
            self._reading.add(name)
            self._run(self._read, name)
        return self._videos.get(name, Video())

    def _picture(self, name: str) -> str:
        return os.path.join(self._folder, f"{os.path.basename(name)}.jpg")

    def _read(self, name: str) -> None:
        self._finish(
            self._keep, name, read_video(self._path_of(name), self._picture(name))
        )

    def _keep(self, name: str, video: Video) -> None:
        self._reading.discard(name)
        self._videos[name] = video
        self._on_read()

    def remove(self, names: Iterable[str]) -> None:
        for name in names:
            self._videos.pop(name, None)
            try:
                os.remove(self._picture(name))
            except OSError:
                pass
