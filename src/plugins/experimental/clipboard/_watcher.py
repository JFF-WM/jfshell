"""Follows the clipboard with wl-paste.

Wayland tells an app about the clipboard only while it has the keyboard, which
the panel seldom has. wl-paste uses the protocol made for clipboard managers and
hears of every copy.
"""

import shutil
import subprocess
import threading
from typing import Callable, Optional, Sequence

from src.shared.wl_paste import child_env

RETRY_SECONDS = 5
TEXT_TYPES = (
    "text/plain;charset=utf-8",
    "text/plain;charset=UTF-8",
    "UTF8_STRING",
    "text/plain",
    "STRING",
    "TEXT",
)
FILES_TYPE = "text/uri-list"


def best_type(offered: Sequence[str]) -> Optional[str]:
    """The type to read: a picture, files, then text."""
    if "image/png" in offered:
        return "image/png"
    # SVG is text to everybody but a browser.
    images = [t for t in offered if t.startswith("image/") and "svg" not in t]
    if images:
        return images[0]
    if FILES_TYPE in offered:
        return FILES_TYPE
    return next((t for t in TEXT_TYPES if t in offered), None)


class Watcher:
    """Calls ``on_copy(first)`` in its own thread for every change.

    ``first`` is true for what was on the clipboard when the watch began.
    """

    def __init__(self, on_copy: Callable[[bool], None], logger):
        self._on_copy = on_copy
        self._logger = logger
        self._stopped = threading.Event()
        self._process: Optional[subprocess.Popen] = None

    def start(self):
        threading.Thread(target=self._run, name="clipboard", daemon=True).start()

    def stop(self):
        self._stopped.set()
        if self._process is not None:
            self._process.terminate()

    def _run(self):
        # The data is read to its end: the app that copied is still writing it.
        command = ["wl-paste", "--watch", "sh", "-c", "cat >/dev/null; echo"]
        if shutil.which("setpriv"):
            # Ends with the panel, also when that one is killed.
            command = ["setpriv", "--pdeathsig", "TERM", *command]
        while not self._stopped.is_set():
            first = True
            try:
                self._process = subprocess.Popen(
                    command,
                    env=child_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
                for _line in self._process.stdout:
                    if self._stopped.is_set():
                        break
                    try:
                        self._on_copy(first)
                    except Exception as error:
                        self._logger.error(f"Clipboard: copy not read: {error}")
                    first = False
                self._process.wait()
            except OSError as error:
                self._logger.error(f"Clipboard: wl-paste did not start: {error}")
            self._stopped.wait(RETRY_SECONDS)
