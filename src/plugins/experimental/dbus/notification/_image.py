"""Which picture a notification brings, read from its hints."""

import os
from typing import Any
from urllib.parse import unquote, urlsplit

from ._activate import get_hint

# "image_path" is the name in version 1.1 of the specification.
IMAGE_PATH_KEYS = ("image-path", "image_path")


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
