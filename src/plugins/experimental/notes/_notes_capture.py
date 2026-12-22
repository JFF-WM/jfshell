"""Captures an area of the screen with jff's own selection."""

import hashlib
import time
from typing import Callable, Optional

from src.core.compositor.ipc import jff_msg, jff_watch
from src.shared import wl_paste

# For the user to choose an area
PATIENCE = 180
# From the end of the selection until the picture is on the clipboard
ARRIVES_IN = 4
TRIES = 6


class CaptureError(Exception):
    """Says why there is no picture, for the user."""


def _picture() -> bytes:
    return wl_paste.read("image/png") if "image/png" in wl_paste.offered_types() else b""


def _digest(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _start():
    """Asks for the selection. A menu that was just closed holds the pointer
    until it moves, so it is moved there and back before another try."""
    for _ in range(TRIES):
        reply = jff_msg("screenshot-area")
        if reply.get("ok"):
            return
        jff_msg("move-cursor-rel 1 0")
        jff_msg("move-cursor-rel -1 0")
        time.sleep(0.15)
    raise CaptureError(reply.get("error") or "jff took no screenshot")


def capture_area(on_chosen: Callable[[], None]) -> Optional[bytes]:
    """Lets the user choose an area. Blocks: not for the GTK thread.

    jff puts a screenshot on the clipboard, which is where it is taken from.

    Args:
        on_chosen: Called when the selection is over; the picture takes a
            moment more.

    Returns:
        The picture as PNG, None when the user cancelled.

    Raises:
        CaptureError: It can't be done here.
    """
    if not wl_paste.available():
        raise CaptureError("Needs wl-paste from wl-clipboard")
    before = _digest(_picture())
    events = jff_watch(["modes"], timeout=1.0)
    started = False
    until = time.monotonic() + PATIENCE
    try:
        for event in events:
            if not started:
                # Listening first, or a quick selection is over before.
                _start()
                started = True
            elif event and event.get("event") == "screenshot" and not event.get("open"):
                break
            if time.monotonic() > until:
                return None
    finally:
        events.close()
    on_chosen()

    until = time.monotonic() + ARRIVES_IN
    while time.monotonic() < until:
        data = _picture()
        if data and _digest(data) != before:
            return data
        time.sleep(0.15)
    return None
