"""Tests: which note goes on which tile (_notes_glance_model.py)."""

import pytest

from src.plugins.experimental.notes import _notes_glance_model as model
from src.plugins.experimental.notes._notes_manager import Note


def note(note_id, text="", **fields):
    if "at" in fields:
        fields |= {"remind_at": fields.pop("at"), "remind_remaining": 1}
    return Note(note_id, "a", text, 0, 0, 0, 0)._replace(**fields)


def tiles(*notes):
    """``{kind: note id}`` and the ids on the text tiles."""
    found = model.arrange(notes)
    kinds = {t.kind: t.note.id if t.note else None for t in found}
    return kinds, [t.note.id for t in found if t.kind == model.TEXT]


@pytest.mark.parametrize("count", [0, 1, 3, 20])
def test_the_tiles_fill_the_grid_once(count):
    spots = [
        (tile.column + x, tile.row + y)
        for tile in model.arrange([note(n) for n in range(count)])
        for x in range(tile.width)
        for y in range(tile.height)
    ]
    assert len(spots) == len(set(spots)) == model.COLUMNS * model.ROWS


def test_each_kind_gets_its_note():
    kinds, texts = tiles(
        note(1, "- [ ] a"),
        note(2, at=200),
        note(3, "- [x] a\n- [ ] b"),
        note(4, at=100),
        note(5, images=("x.png",)),
        note(6),
    )
    assert kinds[model.NEXT] == 4 and kinds[model.LATER] == 2
    assert kinds[model.LIST] == 1 and kinds[model.PROGRESS] == 3
    assert kinds[model.PICTURE] == 5 and texts == [6]


def test_a_note_stands_on_one_tile():
    found = model.arrange([note(1, at=100, images=("x.png",)), note(2), note(3)])
    ids = [tile.note.id for tile in found if tile.note]
    assert sorted(ids) == [1, 2, 3]


def test_a_list_with_a_reminder_can_still_be_ticked():
    kinds, _ = tiles(note(1, "- [ ] a", at=100))
    assert kinds[model.NEXT] == kinds[model.LIST] == 1
    assert model.PROGRESS not in kinds


def test_a_finished_list_stays_until_there_is_another():
    kinds, texts = tiles(note(1, "- [x] a"))
    assert kinds[model.LIST] == 1 and texts == []
    kinds, texts = tiles(note(1, "- [x] a"), note(2, "- [ ] b"))
    assert kinds[model.LIST] == 2 and texts == [1]


def test_a_note_without_words_has_no_tile():
    kinds, texts = tiles(note(1, "- [ ] ", content="2026-12-23 10:00:00 "), note(2))
    assert kinds[model.LIST] is None and texts == [2]


def test_a_task_goes_after_the_last_one():
    assert model.add_item("", "a") == "- [ ] a"
    assert model.add_item("- [x] a\n\nend", "b") == "- [x] a\n- [ ] b\n\nend"
    assert model.add_item("words", "b") == "words\n- [ ] b"


def test_a_text_takes_the_color_of_its_spot():
    found = model.arrange([note(n) for n in range(4)])
    looks = [t.look for t in found if t.kind == model.TEXT]
    assert looks == [model.PROGRESS, model.LATER, model.PICTURE, ""]


def test_open_items_come_first():
    items, more = model.items_shown(note(1, "- [x] a\n- [ ] b\n- [x] c\n- [ ] d"), 3)
    assert [item.text for item in items] == ["b", "d", "a"] and more == 1
    assert items[0].line == 1


@pytest.mark.parametrize(
    "seconds, words",
    [
        (-5, "now"), (0, "now"), (1, "1 min"), (720, "12 min"), (3600, "1:00"),
        (9600, "2:40"), (86399, "1 day"), (86400, "1 day"), (5 * 86400, "5 days"),
    ],
)  # fmt: skip
def test_countdown(seconds, words):
    assert model.countdown(1000 + seconds, 1000) == words
