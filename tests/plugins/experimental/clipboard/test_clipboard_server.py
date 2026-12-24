"""Tests: the clipboard history on disk (clipboard_server.py)."""

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

aiosqlite = pytest.importorskip("aiosqlite")

from src.plugins.experimental.clipboard import _watcher  # noqa: E402
from src.plugins.experimental.clipboard import clipboard_server as module  # noqa: E402
from src.shared import picture_words  # noqa: E402

SECRET = "Xk9#vQ2!mZp4Lw"


@pytest.fixture
def server(tmp_path, monkeypatch):
    paths = SimpleNamespace(get_data_path=lambda _: str(tmp_path / "db" / "clips.db"))
    monkeypatch.setattr(module, "PathHandler", lambda _panel: paths)
    plugin = module.get_plugin_class()

    class Server(plugin):
        path_handler = paths
        aiosqlite = module.__dict__.get("aiosqlite", aiosqlite)
        logger = SimpleNamespace(error=print, warning=print)
        settings = {
            "server/max_items": 3,
            "server/password_seconds": 60,
            "server/read_pictures": False,
        }

        def __init__(self):
            self.changes = 0
            self._secrets, self._last_secret = {}, 0
            self._self_copy = None
            self.on_change = None
            self.db_path = paths.get_data_path("")
            self.assets_path = str(tmp_path / "db" / "assets")
            (tmp_path / "db" / "assets").mkdir(parents=True)
            self._panel_instance = None

        def setting(self, key):
            return self.settings[key]

    made = Server()
    made.on_start()
    return made


def contents(server):
    return [clip.content for clip in asyncio.run(server.get_items())]


def add(server, *texts, app=""):
    for text in texts:
        asyncio.run(server.add_item(text, app))


def test_a_file_of_the_user_is_never_deleted(server, tmp_path):
    file = tmp_path / "holiday.txt"
    file.write_text("mine")
    add(server, file.as_uri())
    item = asyncio.run(server.get_items())[0]
    asyncio.run(server.delete_item(item.id))
    add(server, file.as_uri())
    asyncio.run(server.clear_all())
    add(server, file.as_uri(), "a", "b", "c", "d")
    assert file.as_uri() not in contents(server)
    assert file.read_text() == "mine"


def test_a_picture_saved_here_goes_with_its_entry(server, tmp_path):
    picture = tmp_path / "db" / "assets" / "clip_1.png"
    picture.write_bytes(b"not really a picture")
    add(server, picture.as_uri())
    asyncio.run(server.clear_all())
    assert not picture.exists()


def test_copied_again_after_it_was_deleted(server):
    add(server, "hello")
    asyncio.run(server.delete_item(asyncio.run(server.get_items())[0].id))
    add(server, "hello")
    assert contents(server) == ["hello"]


def test_pinned_entries_stay_and_take_no_room(server):
    add(server, "keep")
    asyncio.run(server.update_pin_status(asyncio.run(server.get_items())[0].id, True))
    add(server, "a", "b", "c", "d")
    assert contents(server) == ["keep", "d", "c", "b"]
    asyncio.run(server.clear_all())
    assert contents(server) == ["keep"]


def test_the_first_app_is_kept(server):
    add(server, "text", app="kitty")
    add(server, "text", app="firefox")
    assert [c.app for c in asyncio.run(server.get_items())] == ["kitty"]


def test_a_password_is_forgotten_and_never_on_disk(server):
    server.secret_seconds = 0.2

    async def run():
        task = asyncio.ensure_future(server.add_item(SECRET, "app"))
        await asyncio.sleep(0.05)
        shown = await server.get_items()
        await task
        return shown, await server.get_items()

    shown, later = asyncio.run(run())
    assert [c.content for c in shown] == [SECRET] and shown[0].secret
    assert later == []
    with open(server.db_path, "rb") as file:
        assert SECRET.encode() not in file.read()


def test_not_a_password_after_all(server):
    async def run():
        task = asyncio.ensure_future(server.add_item(SECRET, "app"))
        await asyncio.sleep(0.05)
        new_id = await server.keep_secret((await server.get_items())[0].id)
        task.cancel()
        return new_id

    new_id = asyncio.run(run())
    (clip,) = asyncio.run(server.get_items())
    assert clip.id == new_id and not clip.secret


def test_an_old_database_gets_the_new_columns(server):
    with sqlite3.connect(server.db_path) as db:
        db.execute("DROP TABLE clipboard_items")
        db.execute(
            "CREATE TABLE clipboard_items (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "content TEXT NOT NULL, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)"
        )
        db.execute("INSERT INTO clipboard_items (content) VALUES ('old')")
    module.verify_db(None)
    assert contents(server) == ["old"]


def test_what_is_read_from_the_clipboard():
    best = _watcher.best_type
    assert best(["text/html", "image/png", "text/plain"]) == "image/png"
    assert best(["text/plain", "text/uri-list"]) == "text/uri-list"
    assert best(["STRING", "text/plain;charset=utf-8"]) == "text/plain;charset=utf-8"
    assert best(["image/svg+xml", "text/plain"]) == "text/plain"
    assert best(["application/x-thing", ""]) is None


def test_languages_for_pictures():
    installed = ["eng", "por", "osd"]
    assert picture_words.languages("", installed, "pt_BR") == "por+eng"
    assert picture_words.languages("", ["eng"], "pt_BR") == "eng"
    assert picture_words.languages("deu+por", installed, "pt_BR") == "por"


def test_a_cycle_does_not_change_the_order(server, monkeypatch):
    recorded = []
    server._in_cycle = []
    monkeypatch.setattr(
        type(server),
        "run_in_async_task",
        lambda _self, task: (recorded.append(task), task.close()),
    )
    server.hold_order(["one", "two"])
    server._record("two\n", "")
    assert recorded == []
    server._record("something new", "")
    server.hold_order([])
    server._record("two", "")
    assert len(recorded) == 2
