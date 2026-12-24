"""What the text of a note holds: checklists, tags and links.

A checklist item is stored as Markdown writes it, ``- [ ] milk``, and shown with
a box that can be clicked.
"""

import re
from typing import List, NamedTuple, Sequence, Tuple

OPEN_BOX, DONE_BOX = "☐ ", "☑ "

_STORED = re.compile(r"^(\s*)[-*] \[( |x|X)\] ?", re.M)
_SHOWN = re.compile(r"^(\s*)([☐☑]) ?", re.M)
TAG = re.compile(r"(?<![\w#/&])#(\w*[^\W\d]\w*(?:[-/]\w+)*)")
LINK = re.compile(r"https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]]")


class Item(NamedTuple):
    """One line of a checklist."""

    line: int
    done: bool
    text: str


def to_shown(text: str) -> str:
    """The stored text with boxes in the place of ``- [ ]``."""
    return _STORED.sub(
        lambda m: m[1] + (OPEN_BOX if m[2] == " " else DONE_BOX), text or ""
    )


def to_stored(text: str) -> str:
    return _SHOWN.sub(lambda m: f"{m[1]}- [{' ' if m[2] == '☐' else 'x'}] ", text)


def items(text: str) -> List[Item]:
    """The checklist items of a stored text."""
    found = []
    for number, line in enumerate((text or "").split("\n")):
        match = _STORED.match(line)
        if match and line[match.end() :].strip():
            words = line[match.end() :].strip()
            found.append(Item(number, match[2] != " ", words))
    return found


def set_done(text: str, line: int, done: bool) -> str:
    """The stored text with the item on ``line`` ticked, or not."""
    lines = text.split("\n")
    if 0 <= line < len(lines):
        lines[line] = _STORED.sub(
            lambda m: f"{m[1]}- [{'x' if done else ' '}] ", lines[line], count=1
        )
    return "\n".join(lines)


def tick(text: str, item: Item, done: bool) -> str:
    """Like :func:`set_done`, for a text that may have changed meanwhile."""
    same = [found for found in items(text) if found.text == item.text]
    if not same:
        return text
    nearest = min(same, key=lambda found: abs(found.line - item.line))
    return set_done(text, nearest.line, done)


def tags(*texts: str) -> List[str]:
    """Every tag once, without the ``#``, in lower case."""
    return list(dict.fromkeys(t.lower() for text in texts for t in TAG.findall(text or "")))


def common_tags(notes: Sequence[Tuple[str, str]], limit: int) -> List[str]:
    """The tags most notes have, of ``[(title, text)]``."""
    counts = {}
    for note in notes:
        for tag in tags(*note):
            counts[tag] = counts.get(tag, 0) + 1
    return sorted(counts, key=lambda tag: (-counts[tag], tag))[:limit]


def split_first_line(text: str) -> Tuple[str, str]:
    """A pasted text as the title and the text of a note."""
    lines = (text or "").strip().split("\n")
    title = lines[0].strip()
    if len(title) > 80:
        cut = title[:80].rsplit(" ", 1)[0]
        return cut + "…", text.strip()
    return title, "\n".join(lines[1:]).strip()


def preview(text: str) -> str:
    """The first line of the text that says something, without its box."""
    for line in (text or "").split("\n"):
        words = _STORED.sub("", line).strip()
        if words:
            return words
    return ""
