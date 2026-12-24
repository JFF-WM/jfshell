"""A picture and the length of the last recordings, made with ffmpeg."""

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

from ._stage import recent_files

PICTURE_WIDTH = 240
TIMEOUT = 15


@dataclass(frozen=True)
class Recent:
    """A recording. ``picture`` and ``seconds`` are None when they can't be read."""

    path: str
    picture: Optional[str]
    seconds: Optional[float]


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return os.path.join(os.path.expanduser(base), "jfshell", "recordings")


def picture_path(path: str, cache: str) -> str:
    """Where the picture of a recording is kept. A changed file gets a new one."""
    info = os.stat(path)
    key = f"{path}\0{info.st_mtime_ns}\0{info.st_size}"
    return os.path.join(cache, hashlib.sha256(key.encode()).hexdigest()[:24] + ".jpg")


def make_picture(path: str, cache: str, run: Callable[..., Any]) -> Optional[str]:
    """The picture of a recording, made the first time it is asked for."""
    picture = picture_path(path, cache)
    if os.path.exists(picture):
        return picture
    return draw_picture(path, picture, run)


def draw_picture(
    path: str, picture: str, run: Callable[..., Any], width: int = PICTURE_WIDTH
) -> Optional[str]:
    """Saves a frame of a video as ``picture``; None when ffmpeg can't read it."""
    os.makedirs(os.path.dirname(picture), exist_ok=True)
    unfinished = picture + ".part"
    # The filter picks a frame that says something, the first one may still be black.
    command = ["ffmpeg", "-v", "error", "-y", "-i", path, "-frames:v", "1"]
    command += ["-vf", f"thumbnail=30,scale={width}:-2", "-f", "mjpeg"]
    run(command + [unfinished], capture_output=True, timeout=TIMEOUT)
    if not os.path.exists(unfinished) or not os.path.getsize(unfinished):
        return None
    os.replace(unfinished, picture)
    return picture


def read_length(path: str, run: Callable[..., Any]) -> Optional[float]:
    command = ["ffprobe", "-v", "error", "-show_entries", "format=duration"]
    command += ["-of", "default=nw=1:nk=1", path]
    result = run(command, capture_output=True, text=True, timeout=TIMEOUT)
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def drop_old_pictures(cache: str, keep: List[str]) -> None:
    """Removes the pictures of recordings that are no longer shown."""
    try:
        names = os.listdir(cache)
    except OSError:
        return
    for name in names:
        path = os.path.join(cache, name)
        if name.endswith(".jpg") and path not in keep:
            try:
                os.unlink(path)
            except OSError:
                pass


def read_recents(
    folder: str,
    limit: int = 3,
    cache: Optional[str] = None,
    run: Callable[..., Any] = subprocess.run,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> List[Recent]:
    """The last recordings of a folder, for a worker thread."""
    cache = cache or cache_dir()
    recents = []
    for path in recent_files(folder, limit):
        picture = seconds = None
        try:
            if which("ffmpeg"):
                picture = make_picture(path, cache, run)
            if which("ffprobe"):
                seconds = read_length(path, run)
        except (OSError, subprocess.SubprocessError):
            pass
        recents.append(Recent(path, picture, seconds))
    drop_old_pictures(cache, [r.picture for r in recents if r.picture])
    return recents
