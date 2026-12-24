"""Which entries a shortcut goes through, and what takes the last one back. No GTK."""

import unicodedata
from typing import List, Sequence, Tuple

from ._clipboard_helpers import IMAGE, Clip, is_terminal

# The longest entry that is taken back one key at a time
KEYS_LENGTH = 300


def choices(
    clips: Sequence[Clip], limit: int, pictures: bool, terminal: bool
) -> List[Clip]:
    """The newest ``limit`` entries that can be pasted and taken back. No passwords."""

    def fits(clip: Clip) -> bool:
        if clip.secret or not clip.content.strip():
            return False
        if clip.kind == IMAGE:
            return pictures and not terminal
        if terminal:
            # Several lines may have run already.
            return "\n" not in clip.content and len(clip.content) <= KEYS_LENGTH
        return True

    newest = sorted(filter(fits, clips), key=lambda clip: int(clip.time or 0), reverse=True)
    return newest[: max(1, limit)]


def _is_plain_word(text: str) -> bool:
    """One word, where each BackSpace takes one character."""
    return len(text) <= KEYS_LENGTH and not any(
        c.isspace() or unicodedata.combining(c) or unicodedata.category(c) == "Cf" or c > "\uffff"
        for c in text
    )


def undo_key(
    clip: Clip, app_id: str, more_terminals: str = ""
) -> Tuple[str, int]:
    """The key that takes a pasted entry back, and how many times.

    Ctrl+Z suspends the program of a terminal. And GTK joins a pasted word to the one
    typed before it, one Ctrl+Z would take both.
    """
    if is_terminal(app_id, more_terminals) or _is_plain_word(clip.content):
        return "BackSpace", len(clip.content)
    return "ctrl+z", 1


class Cycle:
    """The entries of one round and where it is.

    ``due`` is set while the shown entry still has to be pasted, ``pasted`` is what is in
    the app and has to go first.
    """

    def __init__(self, clips: Sequence[Clip], window: dict):
        self.clips = list(clips)
        self.window = window
        self.index = -1
        self.pasted = None
        self.due = False

    @property
    def clip(self) -> Clip:
        return self.clips[self.index]

    def step(self, by: int) -> Clip:
        """To the next entry, or the one before with -1. After the last comes the first."""
        if self.index < 0 and by > 0:
            self.index = 0
        else:
            self.index = (max(self.index, 0) + by) % len(self.clips)
        self.due = True
        return self.clip
