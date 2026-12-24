import os
import sqlite3
from src.shared.path_handler import PathHandler


def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.clipboard_server",
        "name": "Clipboard Server",
        "version": "2.0.0",
        "enabled": True,
        "description": "Records what is copied: texts, files and pictures, with the app they come from. Passwords stay in memory for a minute.",
    }


def verify_db(panel_instance):
    path_handler = PathHandler(panel_instance)
    db_path = path_handler.get_data_path("db/clipboard/clipboard_server.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS clipboard_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                label TEXT DEFAULT NULL,
                is_pinned INTEGER DEFAULT 0,
                thumbnail TEXT DEFAULT NULL,
                content_hash TEXT DEFAULT NULL
            )
        """)

        known = {row[1] for row in conn.execute("PRAGMA table_info(clipboard_items)")}
        for column, kind in (
            ("label", "TEXT DEFAULT NULL"),
            ("is_pinned", "INTEGER DEFAULT 0"),
            ("thumbnail", "TEXT DEFAULT NULL"),
            ("content_hash", "TEXT DEFAULT NULL"),
            # The app it was copied in
            ("app", "TEXT DEFAULT NULL"),
            # The words in a picture; NULL until it was read
            ("words", "TEXT DEFAULT NULL"),
            # The user said that it is no password
            ("plain", "INTEGER DEFAULT 0"),
        ):
            if column not in known:
                conn.execute(f"ALTER TABLE clipboard_items ADD COLUMN {column} {kind}")
        conn.commit()


def get_plugin_class():
    import asyncio
    import hashlib
    import time
    from pathlib import Path
    from urllib.parse import unquote, urlsplit

    from gi.repository import Gdk, GdkPixbuf, GLib

    from src.plugins.core._base import BasePlugin
    from src.shared import picture_words, wl_paste

    from . import _watcher
    from ._clipboard_helpers import Clip, file_paths, is_forgotten, kind_of

    THUMBNAIL_SIDE = 250
    READ_DELAY = 20
    # Set by password managers (KeePassXC and others) on what they copy
    SECRET_MARK = "x-kde-passwordManagerHint"

    class AsyncClipboardServer(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self._self_copy = None
            # Entries a shortcut goes through, which keep their place meanwhile
            self._in_cycle = []
            # While on, nothing that is copied is recorded.
            self.private = False
            # Called in the loop's thread after the history changed
            self.on_change = None
            # Passwords, never written to disk: {negative id: Clip}
            self._secrets = {}
            self._last_secret = 0
            self._reading = None
            self._watcher = None
            # When the panel itself copied something
            self._own_copy = 0.0
            self.db_path = self.path_handler.get_data_path(
                "db/clipboard/clipboard_server.db"
            )
            self.assets_path = os.path.join(os.path.dirname(self.db_path), "assets")
            os.makedirs(self.assets_path, exist_ok=True)

        def on_start(self):
            self.max_items = self.setting("server/max_items")
            self.secret_seconds = self.setting("server/password_seconds")
            verify_db(self._panel_instance)

        async def start(self):
            self.on_start()
            self._reading = asyncio.Lock()
            self.schedule_in_gtk_thread(self._listen)
            # The panel has enough to do while it starts.
            await asyncio.sleep(READ_DELAY)
            await self.read_pictures()

        def _listen(self):
            display = Gdk.Display.get_default()
            if display:
                self.clipboard = display.get_clipboard()
                self.clipboard.connect("changed", self._on_clipboard_changed)
            if wl_paste.available():
                self._watcher = _watcher.Watcher(self._on_copy, self.logger)
                self._watcher.start()
            else:
                self.logger.warning(
                    "Clipboard: without wl-paste (wl-clipboard) copies are missed "
                    "while the panel does not have the keyboard."
                )

        def on_disable(self):
            if self._watcher is not None:
                self._watcher.stop()
                self._watcher = None

        def _changed(self):
            if self.on_change is not None:
                self.on_change()

        # What is copied

        def mark_self_copy(self, content, window=1.5):
            """Tell the server that the client is copying history item ``content``,
            so it is not captured again as a new item."""
            self._self_copy = (content, time.monotonic() + window)

        def _is_self_copy(self, content):
            """Files and pictures come back in another form than they are stored."""
            if self._self_copy is None:
                return False
            marked, until = self._self_copy
            if time.monotonic() > until:
                self._self_copy = None
                return False
            same = content.strip() == marked.strip() or (
                bool(file_paths(marked)) and bool(file_paths(content))
            )
            if same:
                self._self_copy = None
                if content != marked:
                    self._cleanup_files(content, None)
                self.run_in_async_task(self.touch_item(marked))
            return same

        def hold_order(self, contents):
            """Copying one of ``contents`` changes nothing until this is called again."""
            self._in_cycle = [content.strip() for content in contents]

        def _is_in_cycle(self, content):
            if not self._in_cycle:
                return False
            if content.strip() in self._in_cycle:
                return True
            # A picture or a file comes back in another form
            paths = file_paths(content)
            if not paths or not any(file_paths(held) for held in self._in_cycle):
                return False
            if self._is_ours(paths[0]):
                self._cleanup_files(content, None)
            return True

        def _record(self, content, app):
            if self._is_in_cycle(content):
                return
            if content.strip() and not self._is_self_copy(content):
                self.run_in_async_task(self.add_item(content.strip(), app))

        async def touch_item(self, content):
            """Move an existing item to the top of the history."""
            async with self.aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    "UPDATE clipboard_items SET timestamp = CURRENT_TIMESTAMP WHERE content = ?",
                    (content,),
                )
                await db.commit()

        def _source_app(self):
            """The app that has the keyboard, which is the one that copied."""
            if time.monotonic() - self._own_copy < 0.5:
                return "org.jfshell"
            window = self.ipc.get_focused_window()
            app = window.get("app_id") if window else None
            return app if app and app != "nil" else ""

        def _on_copy(self, first):
            """Something was copied. In the watcher's thread."""
            app = "" if first else self._source_app()
            offered = wl_paste.offered_types()
            if self.private or SECRET_MARK in offered:
                return
            kind = _watcher.best_type(offered)
            data = wl_paste.read(kind) if kind else b""
            if not data:
                return
            if kind.startswith("image/"):
                path = self._new_picture_path()
                if kind == "image/png":
                    Path(path).write_bytes(data)
                else:
                    Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)).save_to_png(path)
                self._record(f"file://{path}", app)
                return
            text = data.decode("utf-8", "replace")
            if kind == _watcher.FILES_TYPE:
                lines = [line.strip() for line in text.splitlines()]
                text = "\n".join(x for x in lines if x and not x.startswith("#"))
            self._record(text, app)

        def _new_picture_path(self):
            return os.path.join(self.assets_path, f"clip_{time.time_ns()}.png")

        def _on_clipboard_changed(self, clipboard):
            """GTK's own news. Only read when there is no wl-paste."""
            if clipboard.is_local():
                self._own_copy = time.monotonic()
            if self._watcher is not None:
                return
            formats = clipboard.get_formats()
            if self.private or formats.contain_mime_type(SECRET_MARK):
                return
            app = self._source_app()
            if formats.contain_gtype(Gdk.Texture.__gtype__):
                clipboard.read_texture_async(None, self._on_image_read_ready, app)
            elif formats.contain_gtype(Gdk.FileList.__gtype__):
                clipboard.read_value_async(
                    Gdk.FileList.__gtype__, 0, None, self._on_files_read_ready, app
                )
            elif formats.contain_gtype(str):
                clipboard.read_text_async(None, self._on_text_read_ready, app)

        def _on_text_read_ready(self, clipboard, result, app):
            try:
                self._record(clipboard.read_text_finish(result) or "", app)
            except Exception as e:
                self.logger.error(f"Clipboard: Failed to read text: {e}")

        def _on_files_read_ready(self, clipboard, result, app):
            try:
                files = clipboard.read_value_finish(result).get_files()
                self._record("\n".join(file.get_uri() for file in files), app)
            except Exception as e:
                self.logger.error(f"Clipboard: Failed to read files: {e}")

        def _on_image_read_ready(self, clipboard, result, app):
            try:
                texture = clipboard.read_texture_finish(result)
                if texture:
                    path = self._new_picture_path()
                    texture.save_to_png(path)
                    self._record(f"file://{path}", app)
            except Exception as e:
                self.logger.error(f"Clipboard: Failed to read image texture: {e}")

        async def add_item(self, content, app=""):
            """Records a copy. One that is there already moves to the top."""
            paths = file_paths(content)
            if self.secret_seconds > 0 and not paths and is_forgotten(content, app):
                if not await self._is_stored(content):
                    await self._add_secret(content, app)
                    return

            own = len(paths) == 1 and self._is_ours(paths[0])
            if own:
                digest = hashlib.sha256(Path(paths[0]).read_bytes()).hexdigest()
            else:
                digest = hashlib.sha256(content.encode("utf-8", "replace")).hexdigest()

            async with self.aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    "SELECT id, content FROM clipboard_items WHERE content_hash = ? LIMIT 1",
                    (digest,),
                )
                found = await cursor.fetchone()
                if found:
                    # The app stays: jff offers a copy again when its app closes,
                    # and another one has the keyboard by then.
                    await db.execute(
                        "UPDATE clipboard_items SET timestamp = CURRENT_TIMESTAMP, "
                        "app = COALESCE(NULLIF(app, ''), ?) WHERE id = ?",
                        (app, found[0]),
                    )
                    if own and content != found[1]:
                        self._cleanup_files(content, None)
                else:
                    image = kind_of(content, paths) == "image"
                    thumbnail = self._make_thumbnail(paths[0], digest) if image else None
                    await db.execute(
                        "INSERT INTO clipboard_items "
                        "(content, thumbnail, content_hash, app) VALUES (?, ?, ?, ?)",
                        (content, thumbnail, digest, app),
                    )
                    await self._drop_oldest(db)
                await db.commit()
            self._changed()
            if own and not found:
                await self.read_pictures()

        async def _drop_oldest(self, db):
            """Pinned items stay, and take no room from the others."""
            cursor = await db.execute(
                "SELECT id, content, thumbnail FROM clipboard_items WHERE is_pinned = 0 "
                "ORDER BY timestamp DESC, id DESC LIMIT -1 OFFSET ?",
                (max(1, self.max_items),),
            )
            for item_id, content, thumbnail in await cursor.fetchall():
                await db.execute("DELETE FROM clipboard_items WHERE id = ?", (item_id,))
                self._cleanup_files(content, thumbnail)

        # Passwords

        async def _is_stored(self, content):
            async with self.aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    "SELECT 1 FROM clipboard_items WHERE content = ? LIMIT 1", (content,)
                )
                return await cursor.fetchone() is not None

        async def _add_secret(self, content, app):
            for item_id, clip in list(self._secrets.items()):
                if clip.content == content:
                    del self._secrets[item_id]
            self._last_secret -= 1
            now = time.time()
            clip = Clip(
                self._last_secret,
                content,
                time=now,
                app=app,
                expires=now + self.secret_seconds,
            )
            self._secrets[clip.id] = clip
            self._changed()
            await asyncio.sleep(self.secret_seconds)
            if self._secrets.pop(clip.id, None) is not None:
                self._changed()

        async def keep_secret(self, item_id):
            """It is no password: record it like everything else. Returns its id."""
            clip = self._secrets.pop(item_id, None)
            async with self.aiosqlite.connect(self.db_path) as db:
                if clip is None:
                    await db.execute(
                        "UPDATE clipboard_items SET plain = 1 WHERE id = ?", (item_id,)
                    )
                else:
                    digest = hashlib.sha256(clip.content.encode()).hexdigest()
                    cursor = await db.execute(
                        "INSERT INTO clipboard_items (content, content_hash, app, plain) "
                        "VALUES (?, ?, ?, 1)",
                        (clip.content, digest, clip.app),
                    )
                    item_id = cursor.lastrowid
                await db.commit()
            return item_id

        # Files

        def _is_ours(self, path):
            """Saved here from the clipboard, not a file of the user's."""
            return Path(path).resolve().parent == Path(self.assets_path).resolve()

        def _cleanup_files(self, content, thumbnail):
            """Removes the picture and thumbnail of an item. A file that the user
            copied is only named by the item and stays."""
            gone = []
            if content.startswith("file://") and "\n" not in content:
                path = unquote(urlsplit(content).path)
                if self._is_ours(path):
                    gone.append(path)
                # Thumbnails were once made next to the picture.
                if thumbnail == f"{path}.thumb":
                    gone.append(thumbnail)
            if thumbnail and self._is_ours(thumbnail):
                gone.append(thumbnail)
            for path in gone:
                try:
                    Path(path).unlink(missing_ok=True)
                except OSError as e:
                    self.logger.error(f"Clipboard: could not remove {path}: {e}")

        def _make_thumbnail(self, path, digest):
            thumbnail = os.path.join(self.assets_path, f"{digest}.thumb")
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    path, THUMBNAIL_SIDE, THUMBNAIL_SIDE, True
                )
                pixbuf.savev(thumbnail, "png", [], [])
            except Exception as e:
                self.logger.warning(f"Clipboard: no thumbnail for {path}: {e}")
                return None
            return thumbnail

        # Words in pictures

        async def read_pictures(self):
            """Reads the pictures that were not read yet, one at a time."""
            if not self.setting("server/read_pictures") or not picture_words.available():
                return
            async with self._reading:
                while True:
                    async with self.aiosqlite.connect(self.db_path) as db:
                        cursor = await db.execute(
                            "SELECT id, content FROM clipboard_items "
                            "WHERE thumbnail IS NOT NULL AND words IS NULL "
                            "ORDER BY timestamp DESC LIMIT 1"
                        )
                        found = await cursor.fetchone()
                    if not found:
                        return
                    words = ""
                    paths = file_paths(found[1])
                    if paths:
                        try:
                            words = await asyncio.get_running_loop().run_in_executor(
                                None,
                                picture_words.read_words,
                                paths[0],
                                self.setting("server/picture_languages"),
                            )
                        except Exception as e:
                            self.logger.warning(f"Clipboard: picture not read: {e}")
                    async with self.aiosqlite.connect(self.db_path) as db:
                        await db.execute(
                            "UPDATE clipboard_items SET words = ? WHERE id = ?",
                            (words, found[0]),
                        )
                        await db.commit()
                    if words:
                        self._changed()

        # The history

        async def get_items(self):
            async with self.aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    "SELECT id, content, label, is_pinned, thumbnail, "
                    "CAST(strftime('%s', timestamp) AS INTEGER), app, words, plain "
                    "FROM clipboard_items ORDER BY is_pinned DESC, timestamp DESC, id DESC"
                )
                rows = await cursor.fetchall()
            clips = [
                Clip(
                    id=row[0],
                    content=row[1],
                    label=row[2],
                    pinned=bool(row[3]),
                    thumbnail=row[4],
                    time=row[5],
                    app=row[6] or "",
                    words=row[7] or "",
                    plain=bool(row[8]),
                )
                for row in rows
            ]
            pinned = [clip for clip in clips if clip.pinned]
            others = [clip for clip in clips if not clip.pinned]
            others += list(self._secrets.values())
            # Stable: items of the same second keep the order of the query.
            others.sort(key=lambda clip: int(clip.time or 0), reverse=True)
            return pinned + others

        async def update_label(self, item_id, label):
            async with self.aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    "UPDATE clipboard_items SET label = ? WHERE id = ?",
                    (label, item_id),
                )
                await db.commit()

        async def update_pin_status(self, item_id, status):
            async with self.aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    "UPDATE clipboard_items SET is_pinned = ? WHERE id = ?",
                    (1 if status else 0, item_id),
                )
                await db.commit()

        async def clear_all(self):
            """Forgets everything that isn't pinned."""
            self._secrets.clear()
            async with self.aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    "SELECT content, thumbnail FROM clipboard_items WHERE is_pinned = 0"
                )
                items = await cursor.fetchall()
                await db.execute("DELETE FROM clipboard_items WHERE is_pinned = 0")
                await db.commit()
            for content, thumbnail in items:
                self._cleanup_files(content, thumbnail)

        async def delete_item(self, item_id):
            if self._secrets.pop(item_id, None) is not None:
                return
            async with self.aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    "SELECT content, thumbnail FROM clipboard_items WHERE id = ?",
                    (item_id,),
                )
                item = await cursor.fetchone()
                await db.execute("DELETE FROM clipboard_items WHERE id = ?", (item_id,))
                await db.commit()
            if item:
                self._cleanup_files(*item)

    return AsyncClipboardServer
