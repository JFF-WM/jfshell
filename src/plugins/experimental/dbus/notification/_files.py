"""The files a notification brings: the picture in its hints, a path in its text."""

import html
import mimetypes
import os
import re
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

# "image_path" is the name in version 1.1 of the specification.
IMAGE_PATH_KEYS = ("image-path", "image_path")
# Files a click opens. For any other kind it opens the folder, so that a click
# never runs what a notification points to.
_OPENED_KINDS = ("image", "video", "audio")
_PATH_START = re.compile(r"(?:(?<=[\s\"'“(:>])|^)(?:file://)?~?/(?=[^\s/])")
# Lines longer than this are not searched for a path.
_MAX_LINE = 1000


def unwrap(value: Any) -> Any:
    """Strip dbus-fast Variants / bytes so hints can be treated as plain data."""
    while hasattr(value, "value") and not isinstance(value, (str, bytes)):
        value = value.value
    if isinstance(value, bytes):
        try:
            return value.decode()
        except UnicodeDecodeError:
            return None
    return value


def get_hint(hints: Any, *keys: str) -> Optional[str]:
    """First non-empty string hint among ``keys`` (None if absent)."""
    if not isinstance(hints, dict):
        return None
    for key in keys:
        value = unwrap(hints.get(key))
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def local_path(value: str) -> str:
    """The path in a ``file://`` address, any other text unchanged."""
    if not value.startswith("file://"):
        return value
    return unquote(urlsplit(value.replace("#", "%23").replace("?", "%3F")).path)


def hinted_image(hints: Any) -> str:
    """The file or the icon name of the ``image-path`` hint (notify-send --icon).

    Empty without the hint, and when the file it names is gone.
    """
    image = local_path(get_hint(hints, *IMAGE_PATH_KEYS) or "")
    if "/" in image and not os.path.isfile(image):
        return ""
    return image


def file_in_text(text: Optional[str]) -> str:
    """The first existing file with its full path in ``text``, or "".

    A path may have spaces, so the longest one that exists is taken from each
    line: ``/home/me/Screenshot from 2026-12-22.png``.
    """
    for line in html.unescape(text or "").splitlines():
        if len(line) > _MAX_LINE:
            continue
        for start in _PATH_START.finditer(line):
            words = line[start.start() :].split(" ")
            while words:
                rest = " ".join(words)
                for name in (rest, rest.rstrip(".,;:!?)>\"'”")):
                    path = os.path.expanduser(local_path(name))
                    if os.path.isfile(path):
                        return path
                words.pop()
    return ""


def target_of(path: str) -> str:
    """What to open for ``path``: the file, or its folder when it is not media."""
    kind = mimetypes.guess_type(path)[0] or ""
    if kind.split("/")[0] in _OPENED_KINDS or kind == "application/pdf":
        return path
    return os.path.dirname(path)
