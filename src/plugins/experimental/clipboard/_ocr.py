"""Reads the words in a picture with tesseract, when it is installed."""

import locale
import os
import shutil
import subprocess
import tempfile
from typing import List

from gi.repository import GdkPixbuf  # pyright: ignore

TIMEOUT = 60
# Letters on a screen are smaller than what tesseract is made for.
SCALE = 2
LARGEST_SIDE = 5000
LANGUAGES = {
    "pt": "por",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "nl": "nld",
    "pl": "pol",
    "ru": "rus",
    "uk": "ukr",
    "tr": "tur",
    "ja": "jpn",
    "ko": "kor",
    "zh": "chi_sim",
}


def available() -> bool:
    return shutil.which("tesseract") is not None


def languages(wanted: str, installed: List[str], system: str) -> str:
    """The value for ``-l``: the setting, else the system's language and English."""
    names = wanted.replace("+", " ").split() or [
        LANGUAGES.get(system[:2].lower(), "eng"),
        "eng",
    ]
    found = [n for n in dict.fromkeys(names) if n in installed]
    return "+".join(found)


def _installed() -> List[str]:
    reply = subprocess.run(
        ["tesseract", "--list-langs"], capture_output=True, text=True, timeout=TIMEOUT
    )
    return reply.stdout.split("\n")[1:]


def read_words(path: str, wanted: str = "") -> str:
    """The text in the picture, line by line. Slow: not for the GTK thread."""
    language = languages(wanted, _installed(), locale.getlocale()[0] or "")
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
    if max(pixbuf.get_width(), pixbuf.get_height()) * SCALE <= LARGEST_SIDE:
        pixbuf = pixbuf.scale_simple(
            pixbuf.get_width() * SCALE,
            pixbuf.get_height() * SCALE,
            GdkPixbuf.InterpType.BILINEAR,
        )
    handle, large = tempfile.mkstemp(suffix=".png", prefix="jfshell-words-")
    os.close(handle)
    try:
        pixbuf.savev(large, "png", ["compression"], ["1"])
        command = ["nice", "-n", "15", "tesseract", large, "-"]
        if language:
            command += ["-l", language]
        env = {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}
        env["OMP_THREAD_LIMIT"] = "1"
        reply = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            env=env,
        )
    finally:
        os.unlink(large)
    lines = [line.strip() for line in reply.stdout.splitlines()]
    return "\n".join(line for line in lines if any(c.isalnum() for c in line))
