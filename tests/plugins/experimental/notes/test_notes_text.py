"""Tests: checklists, tags and links in a note (_notes_text.py)."""

from src.plugins.experimental.notes import _notes_text as text

STORED = "intro\n- [ ] milk\n  - [x] bread\nend"


def test_boxes_there_and_back():
    assert text.to_shown(STORED) == "intro\n☐ milk\n  ☑ bread\nend"
    assert text.to_stored(text.to_shown(STORED)) == STORED


def test_items():
    assert text.items(STORED) == [(1, False, "milk"), (2, True, "bread")]
    assert text.items("- [ ] \n[ ] no") == []


def test_ticking():
    done = text.set_done(STORED, 1, True)
    assert "- [x] milk" in done
    assert text.set_done(done, 1, False) == STORED
    assert text.set_done(STORED, 99, True) == STORED


def test_ticking_in_a_text_that_changed():
    milk = text.items(STORED)[0]
    moved = "- [ ] tea\n" + STORED
    assert text.tick(moved, milk, True) == moved.replace("[ ] milk", "[x] milk")
    assert text.tick("- [ ] tea", milk, True) == "- [ ] tea"


def test_tags():
    assert text.tags("Buy #Casa", "#casa #a-b https://x.y/#top c#d #12") == ["casa", "a-b"]
    notes = [("#a", ""), ("", "#b #a"), ("#c", "")]
    assert text.common_tags(notes, 2) == ["a", "b"]


def test_links_end_before_punctuation():
    assert text.LINK.findall("see (https://a.b/c?d=1), ok") == ["https://a.b/c?d=1"]


def test_pasted_text_gets_a_title():
    assert text.split_first_line("one\ntwo\nthree") == ("one", "two\nthree")
    title, rest = text.split_first_line("word " * 40)
    assert len(title) <= 81 and rest == ("word " * 40).strip()


def test_preview():
    assert text.preview("\n- [ ] milk\nx") == "milk"
