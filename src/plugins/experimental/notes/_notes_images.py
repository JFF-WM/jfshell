"""Image and video files attached to notes, kept in one directory next to the
database."""

import os
import shutil
import uuid

from ._notes_videos import EXTENSIONS as VIDEO_EXTENSIONS

EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg")


class ImageStore:
    def __init__(self, directory):
        self.directory = str(directory)

    def path(self, name: str) -> str:
        return os.path.join(self.directory, os.path.basename(name))

    def new_name(self, extension: str) -> str:
        os.makedirs(self.directory, exist_ok=True)
        return f"{uuid.uuid4().hex}{extension.lower()}"

    def add(self, source: str, move: bool = False) -> str:
        """Copy (or move) ``source`` into the store and return its new name."""
        extension = os.path.splitext(source)[1].lower()
        if extension not in EXTENSIONS + VIDEO_EXTENSIONS:
            raise ValueError(f"unsupported file type: {extension or source}")
        name = self.new_name(extension)
        try:
            (shutil.move if move else shutil.copyfile)(source, self.path(name))
        except OSError:
            self.remove([name])  # half a file, when the disk is full
            raise
        return name

    def remove(self, names):
        for name in names:
            try:
                os.remove(self.path(name))
            except FileNotFoundError:
                pass

    def prune(self, referenced):
        """Delete files no note refers to (drafts left behind by a crash)."""
        if not os.path.isdir(self.directory):
            return
        self.remove(set(os.listdir(self.directory)) - set(referenced))
