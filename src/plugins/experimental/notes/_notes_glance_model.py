"""Which note goes on which tile of the overview."""

from typing import List, NamedTuple, Optional, Sequence



from src.shared.i18n import tr

from . import _notes_text as notes_text
from ._notes_format import split_content

NEXT, PROGRESS, LIST, LATER = "next", "progress", "list", "later"
PICTURE, TEXT, ADD, DAYS, EMPTY = "picture", "text", "add", "days", "empty"
COLUMNS, ROWS = 4, 3


class Tile(NamedTuple):
    kind: str
    note: Optional[object]
    column: int
    row: int
    width: int = 1
    height: int = 1
    look: str = ""  # the color of the spot, whatever stands on it


def has_open_items(note) -> bool:
    return any(not item.done for item in notes_text.items(note.description))


def main_list(notes: Sequence):
    """The list new tasks go to: one with something left, else one that is done."""
    lists = [note for note in notes if notes_text.items(note.description)]
    return next((n for n in lists if has_open_items(n)), lists[0] if lists else None)


def says_something(note) -> bool:
    title = split_content(note.content)[1]
    return bool(title or note.images or notes_text.preview(note.description))


def add_item(text: str, item: str) -> str:
    """The stored text with an open item after its last one."""
    lines = (text or "").rstrip().split("\n")
    items = notes_text.items(text)
    lines.insert(items[-1].line + 1 if items else len(lines), f"- [ ] {item}")
    return "\n".join(lines).lstrip("\n")


def arrange(notes: Sequence) -> List[Tile]:
    """The tiles for ``notes``, which come pinned first, then the last changed.

    A note stands on one tile, except the list to tick: it is there even when
    it is also what comes next.
    """
    notes = [note for note in notes if says_something(note)]
    timed = sorted((n for n in notes if n.next_reminder), key=lambda n: n.next_reminder)
    coming = timed[0] if timed else None
    lists = [note for note in notes if has_open_items(note)]
    main = main_list(notes)
    used = {note.id for note in (coming, main) if note}

    def take(wanted):
        note = next((n for n in wanted if n.id not in used), None)
        if note:
            used.add(note.id)
        return note

    special = {
        LATER: take(timed),
        PROGRESS: take(lists),
        PICTURE: take(note for note in notes if note.images),
    }
    text = take(notes)

    def small(kind, column, row):
        note = special[kind]
        if note:
            return Tile(kind, note, column, row)
        note = take(notes)
        return Tile(TEXT if note else EMPTY, note, column, row, look=kind)

    return [
        Tile(NEXT, coming, 0, 0, width=2),
        small(PROGRESS, 2, 0),
        Tile(LIST, main, 3, 0, height=2),
        small(LATER, 0, 1),
        Tile(ADD, None, 1, 1, width=2),
        small(PICTURE, 0, 2),
        Tile(TEXT if text else EMPTY, text, 1, 2),
        Tile(DAYS, None, 2, 2, width=2),
    ]


def items_shown(note, limit: int):
    """The items for a tile, the open ones first: ``(items, how many more)``."""
    items = sorted(notes_text.items(note.description), key=lambda item: item.done)
    return items[:limit], max(0, len(items) - limit)


def countdown(at: int, now: float) -> str:
    """``now``, ``12 min``, ``2:40`` or ``3 days`` until ``at``."""
    minutes = int(at - now + 59) // 60
    if minutes <= 0:
        return tr("now")
    if minutes < 60:
        return tr("{minutes} min", minutes=minutes)
    if minutes < 24 * 60:
        return f"{minutes // 60}:{minutes % 60:02}"
    days = round(minutes / 1440)
    return tr("1 day") if days == 1 else tr("{days} days", days=days)
