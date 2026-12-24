"""Tests: the notes on disk (_notes_manager.py)."""

import asyncio
import sqlite3
from datetime import datetime

import pytest

from src.plugins.experimental.notes._notes_manager import (
    Note,
    NotesManager,
    after_reminder,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def manager(tmp_path):
    return NotesManager(str(tmp_path / "notes.db"))


def notes_of(manager):
    return run(manager.get_notes())


def test_add_and_change(manager):
    first = run(manager.add_note("2026-11-23 10:00:00 hello", "body", ("x.png",)))
    (note,) = notes_of(manager)
    assert (note.id, note.description, note.images) == (first, "body", ("x.png",))
    assert note.updated > 0 and not note.pinned and note.next_reminder == 0
    run(manager.update(first, description="new", images=()))
    (note,) = notes_of(manager)
    assert (note.content, note.description, note.images) == (
        "2026-11-23 10:00:00 hello",
        "new",
        (),
    )


def test_a_draft_comes_with_its_choices(manager):
    run(manager.add_note("a", "", (), pinned=True, app="steam", remind_at=5))
    (note,) = notes_of(manager)
    assert (note.pinned, note.app, note.remind_at) == (True, "steam", 5)


def test_unknown_fields_are_refused(manager):
    with pytest.raises(ValueError):
        run(manager.update(1, id=3))
    with pytest.raises(ValueError):
        run(manager.update(1))


def test_only_writing_changes_the_date(manager):
    note_id = run(manager.add_note("a"))
    with sqlite3.connect(manager.db_path) as db:
        db.execute("UPDATE notes SET timestamp = '2020-01-01 00:00:00'")
    run(manager.update(note_id, pinned=True))
    old = notes_of(manager)[0].updated
    run(manager.update(note_id, description="b"))
    assert notes_of(manager)[0].updated > old == 1577836800


def test_pinned_first(manager):
    first = run(manager.add_note("a"))
    second = run(manager.add_note("b"))
    assert [n.id for n in notes_of(manager)] == [second, first]
    run(manager.update(first, pinned=True))
    assert [n.id for n in notes_of(manager)] == [first, second]


def test_trash(manager):
    gone = run(manager.add_note("a", "", ("a.png",)))
    kept = run(manager.add_note("b", "", ("b.png",)))
    run(manager.trash([gone], 1000))
    assert [n.id for n in notes_of(manager)] == [kept]
    assert [n.id for n in run(manager.get_trash())] == [gone]
    assert sorted(run(manager.file_names())) == ["a.png", "b.png"]
    assert run(manager.delete_trashed(999)) == []
    run(manager.restore([gone]))
    assert len(notes_of(manager)) == 2
    run(manager.trash([gone], 1000))
    assert run(manager.delete_trashed(1000)) == ["a.png"]
    assert run(manager.get_trash()) == [] and len(notes_of(manager)) == 1


def test_due_reminders(manager):
    fields = {"remind_remaining": 1}
    due = run(manager.add_note("due", remind_at=100, **fields))
    run(manager.add_note("later", remind_at=101, **fields))
    snoozed = run(manager.add_note("snoozed", snooze_at=100))
    trashed = run(manager.add_note("trashed", remind_at=1, **fields))
    run(manager.trash([trashed], 1))
    assert {n.id for n in run(manager.get_due_reminders(100))} == {due, snoozed}


def note(**fields):
    return Note(1, "a", "", 0, 0, 0, 0)._replace(**fields)


def test_after_a_reminder_that_comes_a_few_times():
    some = note(remind_at=100, remind_interval=60, remind_remaining=2)
    assert after_reminder(some, 105) == {
        "remind_at": 165,
        "remind_remaining": 1,
        "snooze_at": 0,
    }
    last = some._replace(remind_remaining=1)
    assert after_reminder(last, 105)["remind_at"] == 0


def test_after_a_weekly_reminder():
    at = int(datetime(2026, 12, 18, 15).timestamp())
    weekly = note(remind_at=at, remind_remaining=1, repeat="weekly")
    now = int(datetime(2026, 12, 18, 15, 1).timestamp())
    after = after_reminder(weekly, now)
    assert datetime.fromtimestamp(after["remind_at"]) == datetime(2026, 12, 25, 15)
    assert "remind_remaining" not in after


def test_a_snooze_leaves_the_next_day_alone():
    at = 10**10
    weekly = note(remind_at=at, remind_remaining=1, repeat="weekly", snooze_at=100)
    assert weekly.next_reminder == 100
    assert after_reminder(weekly, 100) == {"snooze_at": 0}


def test_an_old_database_keeps_its_notes(tmp_path):
    path = tmp_path / "notes.db"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "content TEXT NOT NULL, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP, "
            "remind_at INTEGER DEFAULT 0, remind_interval INTEGER DEFAULT 0, "
            "remind_remaining INTEGER DEFAULT 0, images TEXT DEFAULT '')"
        )
        db.execute(
            "INSERT INTO notes (content, remind_at, remind_interval, "
            "remind_remaining, images) VALUES ('old', 7, 300, 2, '[\"x.png\"]')"
        )
    (old,) = notes_of(NotesManager(str(path)))
    assert (old.content, old.remind_at, old.remind_remaining) == ("old", 7, 2)
    assert old.images == ("x.png",) and old.words == {} and old.reminds
    assert len(old.uid) == 32 and old.changed == old.written == old.updated * 1000
    with sqlite3.connect(f"{path}.before-sync") as copy:
        assert copy.execute("SELECT content FROM notes").fetchall() == [("old",)]
        columns = {row[1] for row in copy.execute("PRAGMA table_info(notes)")}
        assert "uid" not in columns
    # The next start leaves both alone.
    assert notes_of(NotesManager(str(path))) == [old]


def test_words_of_images(manager):
    note_id = run(manager.add_note("a", "", ("x.png", "y.png")))
    run(manager.set_words(note_id, "x.png", "hello"))
    run(manager.set_words(note_id, "y.png", ""))
    assert notes_of(manager)[0].words == {"x.png": "hello", "y.png": ""}


def test_a_new_database_needs_no_copy(manager, tmp_path):
    run(manager.add_note("a"))
    assert [p.name for p in tmp_path.iterdir()] == ["notes.db"]


def test_every_note_has_its_own_uid(manager):
    run(manager.add_note("a"))
    run(manager.add_note("b"))
    first, second = notes_of(manager)
    assert len(first.uid) == 32 and first.uid != second.uid
    with pytest.raises(ValueError):
        run(manager.update(first.id, uid="x"))


def test_changes_are_counted(manager):
    note_id = run(manager.add_note("a", "", ("x.png",)))
    (new,) = notes_of(manager)
    assert new.changed == new.written > 0
    run(manager.update(note_id, pinned=True))
    (pinned,) = notes_of(manager)
    assert pinned.changed > new.changed and pinned.written == new.written
    run(manager.update(note_id, description="b"))
    (edited,) = notes_of(manager)
    assert edited.written == edited.changed > pinned.changed
    run(manager.set_words(note_id, "x.png", "hello"))
    assert notes_of(manager)[0].changed == edited.changed
    run(manager.trash([note_id], 1000))
    (trashed,) = run(manager.get_trash())
    assert trashed.changed > edited.changed and trashed.uid == new.uid


def test_a_clock_that_was_set_back(manager):
    note_id = run(manager.add_note("a"))
    ahead = 10**14
    with sqlite3.connect(manager.db_path) as db:
        db.execute("UPDATE notes SET changed = ?", (ahead,))
    run(manager.update(note_id, description="b"))
    assert notes_of(manager)[0].changed == ahead + 1
    run(manager.add_note("c"))
    assert notes_of(manager)[0].changed == ahead + 2


def test_a_deleted_note_is_remembered(manager):
    run(manager.trash([run(manager.add_note("a"))], 1000))
    (gone,) = run(manager.get_trash())
    run(manager.delete_trashed(1000))
    with sqlite3.connect(manager.db_path) as db:
        ((uid, changed),) = db.execute("SELECT uid, changed FROM deleted").fetchall()
    assert uid == gone.uid and changed > gone.changed
    run(manager.add_note("b"))
    assert notes_of(manager)[0].changed > changed


def test_the_last_change(manager):
    assert run(manager.last_change()) == 0
    first = run(manager.add_note("a"))
    run(manager.add_note("b"))
    run(manager.update(first, pinned=True))
    note = run(manager.get_note(first))
    assert note.pinned and run(manager.last_change()) == note.changed
    assert run(manager.get_note(99)) is None


def test_many_changes_of_a_text_at_once(manager):
    note_id = run(manager.add_note("a", "x"))

    async def write():
        await asyncio.gather(
            *(manager.rewrite(note_id, lambda t, n=n: f"{t}{n}", pinned=True) for n in range(9))
        )

    run(write())
    (note,) = notes_of(manager)
    assert sorted(note.description) == sorted("x012345678") and note.pinned
    run(manager.rewrite(99, str.upper))


def test_videos_are_apart_from_images(manager):
    note = run(manager.add_note("a", "", ("a.png",), videos=["a.mp4"]))
    assert run(manager.add_videos(note, ["b.mp4"]))
    (stored,) = notes_of(manager)
    assert stored.images == ("a.png",) and stored.videos == ("a.mp4", "b.mp4")
    assert stored.files == ("a.png", "a.mp4", "b.mp4")
    assert sorted(run(manager.file_names())) == ["a.mp4", "a.png", "b.mp4"]
    run(manager.trash([note], 1000))
    assert not run(manager.add_videos(note, ["c.mp4"]))
    assert run(manager.delete_trashed(1000)) == ["a.png", "a.mp4", "b.mp4"]
