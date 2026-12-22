"""Past updates, read from the log of pacman."""

import re
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from ._parse import Update

_ENTRY = re.compile(
    r"^\[([^\]]+)\] \[ALPM\] (?:upgraded|downgraded) (\S+) \((\S+) -> (\S+)\)$"
)
_FORMATS = ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M")
# Updates closer than this are shown as one (repositories first, then the AUR).
_GAP = timedelta(minutes=10)
_MAX_BYTES = 8_000_000


class Batch(NamedTuple):
    """The packages that changed together."""

    when: datetime
    updates: list[Update]


def _moment(text: str) -> Optional[datetime]:
    for pattern in _FORMATS:
        try:
            return datetime.strptime(text, pattern).astimezone()
        except ValueError:
            continue
    return None


def parse_history(text: str) -> list[Batch]:
    """Every update in the log, the newest first."""
    batches: list[Batch] = []
    stamp, moment, last = "", None, None
    for line in text.splitlines():
        m = _ENTRY.match(line)
        if not m:
            continue
        if m.group(1) != stamp:
            stamp, moment = m.group(1), _moment(m.group(1))
        if moment is None:
            continue
        if last is None or abs(moment - last) > _GAP:
            batches.append(Batch(moment, []))
        batches[-1].updates.append(Update(m.group(2), m.group(3), m.group(4)))
        last = moment
    for batch in batches:
        batch.updates.sort(key=lambda update: update.name.lower())
    return batches[::-1]


def read_history(path: str) -> list[Batch]:
    """The updates in the log at ``path``; empty when it can't be read."""
    try:
        with open(path, "rb") as log:
            size = log.seek(0, 2)
            log.seek(max(0, size - _MAX_BYTES))
            return parse_history(log.read().decode(errors="replace"))
    except OSError:
        return []


def search(batches: list[Batch], text: str) -> list[Batch]:
    """The batches that changed a package with ``text`` in its name, only with those."""
    wanted = text.strip().lower()
    if not wanted:
        return batches
    found = (
        Batch(b.when, [u for u in b.updates if wanted in u.name.lower()])
        for b in batches
    )
    return [batch for batch in found if batch.updates]
