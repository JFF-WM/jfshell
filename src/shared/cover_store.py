"""Copies of the pictures that media players announce.

A player may still announce a picture that is gone, for example a kept Firefox after jff
starts again. The panel shows the copy, so the picture stays.
"""

import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

COPIES_KEPT = 30
MAX_BYTES = 20 * 1024 * 1024


def default_folder() -> Path:
    """In /tmp: it outlives the panel and jff, and is empty after a boot."""
    return Path(tempfile.gettempdir()) / f"jfshell-covers-{os.getuid()}"


class CoverStore:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = Path(folder or default_folder())

    def address(self, player: str, announced: str) -> str:
        """Where to read the picture ``player`` announces.

        The address changes when the picture does, even if the player keeps using the
        same file. Pictures that are not files, and those with no copy, stay as announced.
        """
        parts = urlsplit(announced)
        if parts.scheme != "file":
            return announced
        try:
            self._check_folder()
            copy = self._copy(player, announced, Path(unquote(parts.path)))
        except (OSError, ValueError):
            return announced
        return copy.as_uri() if copy else announced

    def _check_folder(self) -> None:
        self.folder.mkdir(mode=0o700, exist_ok=True)
        info = self.folder.lstat()
        # Everyone can write in /tmp: another user's folder is not ours to trust.
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise PermissionError(self.folder)

    def _copy(self, player: str, announced: str, source: Path) -> Path | None:
        key = hashlib.sha256(f"{player}\n{announced}".encode()).hexdigest()[:24]
        try:
            info = source.stat()
        except OSError:
            info = None
        if (
            not info
            or not stat.S_ISREG(info.st_mode)
            or not 0 < info.st_size < MAX_BYTES
        ):
            return self._newest(key)
        copy = self.folder / f"{key}-{info.st_mtime_ns:x}-{info.st_size:x}"
        if copy.exists():
            return copy
        part = self.folder / f"{key}.part"
        try:
            shutil.copyfile(source, part)
            part.replace(copy)
        except OSError:
            part.unlink(missing_ok=True)
            return self._newest(key)
        self._clean(key, copy)
        return copy

    def _newest(self, key: str) -> Path | None:
        copies = self.folder.glob(f"{key}-*")
        return max(copies, key=lambda copy: copy.stat().st_mtime_ns, default=None)

    def _clean(self, key: str, new: Path) -> None:
        """Drops the older pictures of this address, and the oldest of all."""
        for old in self.folder.glob(f"{key}-*"):
            if old != new:
                old.unlink(missing_ok=True)
        copies = sorted(self.folder.iterdir(), key=lambda copy: copy.stat().st_mtime_ns)
        for old in copies[:-COPIES_KEPT]:
            old.unlink(missing_ok=True)
