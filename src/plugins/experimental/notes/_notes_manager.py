"""Async SQLite storage for the notes plugin."""

import asyncio
import json
import os
import time
import uuid
from typing import Callable, Dict, List, NamedTuple, Optional

import aiosqlite

from ._notes_dates import MONTHLY, next_after


class Note(NamedTuple):
    id: int
    content: str
    description: str
    remind_at: int
    # Seconds between the times of a reminder that comes a few times; the day
    # of the month of a monthly one
    remind_interval: int
    remind_remaining: int
    updated: int  # unix seconds of the last change
    images: tuple = ()  # file names in the image store
    pinned: bool = False
    app: str = ""  # shown when this app opens
    repeat: str = ""  # daily, weekly, monthly
    snooze_at: int = 0
    trashed: int = 0  # when it went to the trash
    words: Dict[str, str] = {}  # what the images say
    uid: str = ""  # the same on every device
    changed: int = 0  # grows with each change of any note, about unix ms
    written: int = 0  # ``changed`` of the last change of the text or images
    videos: tuple = ()  # apart from the images, which the phone shows too

    @property
    def files(self) -> tuple:
        return self.images + self.videos

    @property
    def reminds(self) -> bool:
        return self.remind_at > 0 and self.remind_remaining > 0

    @property
    def next_reminder(self) -> int:
        """When it is heard next, 0 for never."""
        times = [self.remind_at] if self.reminds else []
        if self.snooze_at:
            times.append(self.snooze_at)
        return min(times, default=0)


_COLUMNS = (
    "id, content, description, remind_at, remind_interval, remind_remaining, "
    "CAST(strftime('%s', timestamp) AS INTEGER), images, pinned, app, repeat, "
    "snooze_at, trashed, words, uid, changed, written, videos"
)
# Added to databases of older versions
_ADDED = (
    ("description", "TEXT DEFAULT ''"),
    ("remind_at", "INTEGER DEFAULT 0"),
    ("remind_interval", "INTEGER DEFAULT 0"),
    ("remind_remaining", "INTEGER DEFAULT 0"),
    ("images", "TEXT DEFAULT ''"),
    ("pinned", "INTEGER DEFAULT 0"),
    ("app", "TEXT DEFAULT ''"),
    ("repeat", "TEXT DEFAULT ''"),
    ("snooze_at", "INTEGER DEFAULT 0"),
    ("trashed", "INTEGER DEFAULT 0"),
    ("words", "TEXT DEFAULT ''"),
    ("uid", "TEXT DEFAULT ''"),
    ("changed", "INTEGER DEFAULT 0"),
    ("written", "INTEGER DEFAULT 0"),
    ("videos", "TEXT DEFAULT ''"),
)
# Changing these is a change of the note, and moves it to the top.
_WRITTEN = {"content", "description", "images", "videos"}
# Kept by the manager itself
_OWN = {"uid", "changed", "written"}
_FIELDS = {name for name, _ in _ADDED} - _OWN | {"content"}
# The next ``changed``: the clock in ms, but always more than the last one, so
# a clock that was set back hides no change.
_NEXT = (
    "MAX(?, 1 + (SELECT COALESCE(MAX(changed), 0) FROM "
    "(SELECT changed FROM notes UNION ALL SELECT changed FROM deleted)))"
)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _to_note(row) -> Note:
    values = list(row)
    values[2] = values[2] or ""
    values[7] = tuple(json.loads(values[7])) if values[7] else ()
    values[8] = bool(values[8])
    values[9] = values[9] or ""
    values[10] = values[10] or ""
    values[13] = json.loads(values[13]) if values[13] else {}
    values[17] = tuple(json.loads(values[17])) if values[17] else ()
    return Note(*values)


def after_reminder(note: Note, now: int) -> dict:
    """The fields to store once a reminder of ``note`` was heard."""
    if not note.reminds or note.remind_at > now:
        return {"snooze_at": 0}
    if note.repeat:
        anchor = note.remind_interval if note.repeat == MONTHLY else 0
        return {
            "remind_at": next_after(note.remind_at, note.repeat, now, anchor),
            "snooze_at": 0,
        }
    remaining = note.remind_remaining - 1
    return {
        "remind_at": now + note.remind_interval if remaining else 0,
        "remind_remaining": remaining,
        "snooze_at": 0,
    }


def done_early(note: Note, when: int) -> dict:
    """The fields to store when the reminder that is due at ``when`` was dealt
    with before it: it moves on as if it had been heard."""
    return after_reminder(note, when)


def later_than(note: Note, when: int, seconds: int) -> dict:
    """The fields to store to be reminded ``seconds`` after ``when`` instead."""
    return {**after_reminder(note, when), "snooze_at": when + seconds}


class NotesManager:
    """All database access for notes; every call opens its own connection."""

    def __init__(self, db_path):
        self.db_path = db_path
        self._ready = False
        self._init_lock = asyncio.Lock()

    async def initialize_db(self):
        """Create the schema, or add the columns older databases lack."""
        async with self._init_lock:
            if self._ready:
                return
            async with aiosqlite.connect(self.db_path) as db:
                await self._back_up(db)
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS notes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        content TEXT NOT NULL,
                        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                cursor = await db.execute("PRAGMA table_info(notes)")
                columns = {row[1] for row in await cursor.fetchall()}
                for name, ddl in _ADDED:
                    if name not in columns:
                        await db.execute(f"ALTER TABLE notes ADD COLUMN {name} {ddl}")
                # What was deleted for good, or another device would bring it back
                await db.execute(
                    "CREATE TABLE IF NOT EXISTS deleted "
                    "(uid TEXT PRIMARY KEY, changed INTEGER NOT NULL)"
                )
                # Notes of older versions
                await db.execute(
                    "UPDATE notes SET uid = lower(hex(randomblob(16))), "
                    "changed = COALESCE(strftime('%s', timestamp), 1) * 1000, "
                    "written = COALESCE(strftime('%s', timestamp), 1) * 1000 "
                    "WHERE uid = ''"
                )
                await db.commit()
            self._ready = True

    async def _back_up(self, db):
        """Copies a database that has no uids yet, before it is changed."""
        cursor = await db.execute("PRAGMA table_info(notes)")
        columns = {row[1] for row in await cursor.fetchall()}
        copy = f"{self.db_path}.before-sync"
        if not columns or "uid" in columns or os.path.exists(copy):
            return
        await db.execute("VACUUM INTO ?", (copy,))

    async def _select(self, rest: str, values=()) -> List[Note]:
        await self.initialize_db()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(f"SELECT {_COLUMNS} FROM notes {rest}", values)
            return [_to_note(row) for row in await cursor.fetchall()]

    async def get_notes(self) -> List[Note]:
        """The notes outside the trash: pinned ones, then the last changed."""
        return await self._select(
            "WHERE trashed = 0 ORDER BY pinned DESC, timestamp DESC, id DESC"
        )

    async def get_trash(self) -> List[Note]:
        return await self._select("WHERE trashed > 0 ORDER BY trashed DESC, id DESC")

    async def get_note(self, note_id: int) -> Optional[Note]:
        return next(iter(await self._select("WHERE id = ?", (note_id,))), None)

    async def last_change(self) -> int:
        """The ``changed`` of the newest change, also one that the phone made."""
        notes = await self._select("ORDER BY changed DESC LIMIT 1")
        return notes[0].changed if notes else 0

    async def get_due_reminders(self, now: int) -> List[Note]:
        return await self._select(
            "WHERE trashed = 0 AND ((remind_remaining > 0 AND remind_at > 0 "
            "AND remind_at <= ?) OR (snooze_at > 0 AND snooze_at <= ?))",
            (now, now),
        )

    async def file_names(self) -> List[str]:
        """The images and videos of every note, also of those in the trash."""
        return [name for note in await self._select("") for name in note.files]

    async def add_videos(self, note_id: int, names) -> bool:
        """False when the note is gone, or in the trash."""
        note = await self.get_note(note_id)
        if note is None or note.trashed:
            return False
        await self.update(note_id, videos=(*note.videos, *names))
        return True

    async def add_note(
        self, content: str, description: str = "", images=(), **fields
    ) -> int:
        await self.initialize_db()
        now = _now_ms()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO notes (content, description, images, uid, changed, "
                f"written) VALUES (?, ?, ?, ?, {_NEXT}, {_NEXT})",
                (
                    content,
                    description,
                    json.dumps(list(images)),
                    uuid.uuid4().hex,
                    now,
                    now,
                ),
            )
            await db.commit()
            note_id = cursor.lastrowid
        if fields:
            await self.update(note_id, **fields)
        return note_id

    async def update(self, note_id: int, **fields):
        """Stores the given fields of a note."""
        await self.initialize_db()
        async with aiosqlite.connect(self.db_path) as db:
            await self._write(db, note_id, fields)
            await db.commit()

    async def rewrite(self, note_id: int, change: Callable[[str], str], **fields):
        """Stores ``change(text)`` of the text as it is now, whoever wrote it last."""
        await self.initialize_db()
        async with aiosqlite.connect(self.db_path) as db:
            # Nobody writes between the reading and the writing.
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                "SELECT description FROM notes WHERE id = ?", (note_id,)
            )
            row = await cursor.fetchone()
            if row is not None:
                text = change(row[0] or "")
                await self._write(db, note_id, {**fields, "description": text})
            await db.commit()

    @staticmethod
    async def _write(db, note_id: int, fields: dict):
        unknown = set(fields) - _FIELDS
        if unknown or not fields:
            raise ValueError(f"no such fields: {unknown or fields}")
        for name in ("images", "videos", "words"):
            if name in fields:
                value = fields[name]
                fields[name] = json.dumps(
                    value if isinstance(value, dict) else list(value)
                )
        for name in ("pinned",):
            if name in fields:
                fields[name] = int(fields[name])
        names, values = [f"{name} = ?" for name in fields], list(fields.values())
        now = _now_ms()
        # The words of an image are found here, nobody changed the note.
        if set(fields) != {"words"}:
            names.append(f"changed = {_NEXT}")
            values.append(now)
        if _WRITTEN & set(fields):
            names += ["timestamp = CURRENT_TIMESTAMP", f"written = {_NEXT}"]
            values.append(now)
        await db.execute(
            f"UPDATE notes SET {', '.join(names)} WHERE id = ?", (*values, note_id)
        )

    async def set_words(self, note_id: int, image: str, words: str):
        """Remembers what an image says; "" for an image without words."""
        for note in await self._select("WHERE id = ?", (note_id,)):
            await self.update(note_id, words={**note.words, image: words})

    async def trash(self, note_ids, now: int):
        await self._mark(note_ids, now)

    async def restore(self, note_ids):
        await self._mark(note_ids, 0)

    async def _mark(self, note_ids, when: int):
        await self.initialize_db()
        async with aiosqlite.connect(self.db_path) as db:
            await db.executemany(
                f"UPDATE notes SET trashed = ?, changed = {_NEXT} WHERE id = ?",
                [(when, _now_ms(), note_id) for note_id in note_ids],
            )
            await db.commit()

    async def delete_trashed(self, before: int) -> List[str]:
        """Deletes what went to the trash until ``before``, for good.

        Returns:
            The images and videos that belonged to those notes.
        """
        notes = await self._select(
            "WHERE trashed > 0 AND trashed <= ?", (before,)
        )
        async with aiosqlite.connect(self.db_path) as db:
            await db.executemany(
                f"INSERT OR REPLACE INTO deleted (uid, changed) VALUES (?, {_NEXT})",
                [(note.uid, _now_ms()) for note in notes],
            )
            await db.executemany(
                "DELETE FROM notes WHERE id = ? AND trashed > 0",
                [(note.id,) for note in notes],
            )
            await db.commit()
        return [name for note in notes for name in note.files]
