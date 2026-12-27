from src.shared.i18n import tr


def get_plugin_metadata(panel):
    id = "org.jfshell.plugin.screenshot"
    container, id = panel.config_handler.get_plugin_container("top-panel-systray", id)
    return {
        "id": id,
        "name": "Screenshot",
        "version": "1.0.0",
        "enabled": True,
        "deps": ["top_panel", "css_generator"],
        "container": container,
        "description": (
            "Takes a picture of an area, a window or a monitor, and draws on it: "
            "arrows, text, step numbers, a marker, and squares over what is private."
        ),
    }


def get_plugin_class():
    import os
    import subprocess
    import tempfile
    from datetime import datetime

    from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

    from src.plugins.core._base import BasePlugin
    from src.plugins.extra.screen_recorder._windows import window_cards
    from src.shared import picture_words
    from src.shared.global_hotkeys import GlobalHotkeys

    from . import _model as model
    from ._drawing import cut_out, open_picture, surface_of
    from ._editor import Editor
    from ._model import BOTH, COPY, EDIT, SAVE, Rect
    from ._screencopy import ScreencopyError, grab
    from ._select import CANCEL, DONE, WORDS, Countdown, Selector, texture_of
    from ._view import PICTURE, RECENTS, ScreenshotView

    TITLE = tr("Screenshot")
    ACTION = "screenshot"
    # Time for the popover to be gone from the screen
    CLOSE_MS = 250
    # The biggest picture of a window that jff gives
    LARGEST = 4096

    class ScreenshotPlugin(BasePlugin):
        """Threading: jff is asked, and files are read and written, on worker threads.
        Every widget is changed on the GTK thread."""

        def on_start(self):
            self.selector = None
            self.countdown = None
            self.hotkeys = None
            self.editors = []
            self._busy = False
            self._timer = 0
            self.button = Gtk.Button(icon_name="tabler-screenshot-symbolic")
            self.button.add_css_class("panel-button")
            self.button.set_tooltip_text(tr("Take a screenshot"))
            self.button.connect("clicked", self._on_clicked)
            self.gtk_helper.add_cursor_effect(self.button)
            self.main_widget = (self.button, "append")
            self.view = ScreenshotView(
                self._on_action, self.gtk_helper.add_cursor_effect
            )
            self.popover = Gtk.Popover(child=self.view)
            self.popover.set_parent(self.button)
            self.popover.connect(
                "notify::visible",
                lambda popover, _: self.button.set_has_tooltip(
                    not popover.get_visible()
                ),
            )
            self.plugins["css_generator"].install_css("screenshot.css")
            self._show_options()

            action = Gio.SimpleAction.new(ACTION, None)
            action.connect("activate", lambda *_: self.take_area())
            self.obj.add_action(action)
            shortcut = self.setting(["shortcut"]).strip()
            if shortcut:
                self.hotkeys = GlobalHotkeys("org.jfshell", self._on_no_shortcut)
                added = self.hotkeys.add(
                    shortcut, tr("Take a screenshot"), self.take_area, lambda: None
                )
                if added and self.hotkeys.open():
                    self.view.show_shortcut(shortcut)

        def on_disable(self):
            if self.hotkeys is not None:
                self.hotkeys.close()
            if self._timer:
                GLib.source_remove(self._timer)
            for open_one in (self.selector, self.countdown):
                if open_one is not None:
                    open_one.close()
            for editor in self.editors:
                editor.window.destroy()
            self.editors = []
            self.obj.remove_action(ACTION)
            if self.popover is not None:
                self.popover.unparent()
                self.popover = None

        def _on_no_shortcut(self, problem):
            self.logger.warning(f"Screenshot: {problem}")
            self.view.show_shortcut("")

        def _tell(self, words, picture="tabler-screenshot-symbolic", title=TITLE):
            self.notify_send(title, words, picture)

        def folder(self):
            """The one of the settings, else where jff puts its own screenshots."""
            chosen = self.setting(["folder"])
            if chosen:
                return os.path.expanduser(chosen)
            folder = os.path.expanduser("~/Pictures/Screenshots")
            pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
            if pictures and not os.path.isdir(folder):
                folder = os.path.join(pictures, "Screenshots")
            return folder

        # The popover

        def _on_clicked(self, *_):
            if self.popover.get_visible():
                self.popover.popdown()
            elif not self._busy:
                self.run_in_thread(self._read_targets)

        def _read_targets(self):
            """Thread: what there is to take, then pictures of it."""
            outputs = self.ipc.list_outputs() or []
            windows = window_cards(self.ipc.list_windows())
            pictures = {}
            try:
                pictures = {name: texture_of(f) for name, f in grab().items()}
            except ScreencopyError as e:
                self.logger.error(f"Screenshot: no picture of the monitors: {e}")
            self.schedule_in_gtk_thread(self._open_popover, outputs, pictures, windows)
            for card in windows:
                found = self.ipc.get_window_thumbnail(
                    int(card.id), PICTURE[0] * 2, PICTURE[1] * 2, own=True
                )
                if not found:
                    continue
                try:
                    texture = Gdk.Texture.new_from_filename(found["path"])
                except GLib.Error as e:
                    self.logger.warning(f"Screenshot: window {card.id}: {e.message}")
                    continue
                self.schedule_in_gtk_thread(
                    self.view.set_window_picture, card.id, texture
                )
            self._read_recents()

        def _read_recents(self):
            """Thread."""
            recents = {}
            for path in model.recent_files(self.folder(), RECENTS):
                try:
                    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                        path, PICTURE[0] * 3, PICTURE[1] * 3, True
                    )
                except GLib.Error:
                    continue
                recents[path] = Gdk.Texture.new_for_pixbuf(pixbuf)
            self.schedule_in_gtk_thread(self.view.show_recents, recents)

        def _open_popover(self, outputs, pictures, windows):
            if self.popover is None or self._busy:
                return
            self.view.show_targets(outputs, pictures, windows)
            self.popover.popup()

        def _show_options(self):
            self.view.show_options(
                *(self.setting([name]) for name in ("pointer", "delay", "after"))
            )

        def _on_action(self, action, value=None):
            if action == "area":
                self.take_area()
            elif action == "screen":
                self._take(lambda: self._take_screen(value))
            elif action == "window":
                self._take(lambda: self._take_window(value))
            elif action == "open":
                self.popover.popdown()
                self.run_in_thread(self._open_file, value)
            elif action == "folder":
                self.popover.popdown()
                os.makedirs(self.folder(), exist_ok=True)
                self.cmd.open_url(self.folder())
            else:
                now = self.setting([action])
                following = {
                    "pointer": not now,
                    "delay": model.next_choice(model.DELAYS, now),
                    "after": model.next_choice(model.AFTER, now),
                }
                self.set_plugin_setting([action], following[action])
                self._show_options()

        # Taking it

        def take_area(self):
            """Freezes the screen for the user to choose a part of it."""
            self._take(self._freeze)

        def _take(self, work):
            """Runs ``work`` in a thread once the popover is gone and the time is up."""
            if self._busy or self.popover is None:
                return
            self._busy = True
            was_open = self.popover.get_visible()
            self.popover.popdown()

            def start():
                self._timer = 0
                self.countdown = None
                self.run_in_thread(self._run, work)
                return GLib.SOURCE_REMOVE

            def gone():
                self._timer = GLib.timeout_add(CLOSE_MS, start)

            delay = self.setting(["delay"])
            if delay > 0:
                self.countdown = Countdown(self.layer_shell, delay, gone)
            elif was_open:
                gone()
            else:
                start()

        def _run(self, work):
            """Thread. ``work`` says True when it goes on by itself."""
            problem = ""
            try:
                if work():
                    return
            except ScreencopyError as e:
                problem = str(e)
            except Exception as e:
                self.logger.exception("Screenshot: it did not work")
                problem = str(e)
            self.schedule_in_gtk_thread(self._over, problem)

        def _over(self, problem=""):
            self._busy = False
            if problem:
                self.logger.error(f"Screenshot: {problem}")
                self._tell(
                    tr("The screenshot did not work: {problem}", problem=problem)
                )

        def _freeze(self):
            """Thread."""
            frames = grab(pointer=self.setting(["pointer"]))
            areas = {}
            for output in self.ipc.list_outputs() or []:
                box = output.get("geometry") or {}
                areas[output.get("name")] = Rect(
                    *(box.get(key) or 0 for key in ("x", "y", "width", "height"))
                )
            self.schedule_in_gtk_thread(
                self._select,
                frames,
                self.ipc.list_windows(),
                areas,
                self.ipc.cursor_position(),
            )
            return True

        def _select(self, frames, windows, areas, pointer):
            self.selector = Selector(
                self.layer_shell,
                frames,
                windows,
                areas,
                pointer,
                picture_words.available(),
                self._on_selected,
            )
            if not self.selector.is_open:
                self._over("no monitor to choose on")

        def _on_selected(self, action, frame, rect):
            self.selector = None
            self._busy = False
            if action != CANCEL:
                surface = cut_out(surface_of(frame), rect)
                self._use(
                    surface, self.setting(["after"]) if action == DONE else action
                )

        def _take_screen(self, name):
            """Thread."""
            frame = grab(pointer=self.setting(["pointer"]), only=name)[name]
            full = Rect(0, 0, frame.width, frame.height)
            self._taken(cut_out(surface_of(frame), full))

        def _take_window(self, card):
            """Thread. The window alone, also what others cover of it."""
            found = self.ipc.get_window_thumbnail(
                int(card.id), LARGEST, LARGEST, own=True
            )
            surface = open_picture(found["path"]) if found else None
            if surface is None:
                raise ScreencopyError(tr("the window is gone"))
            self._taken(surface)

        def _taken(self, surface):
            self.schedule_in_gtk_thread(self._use, surface, self.setting(["after"]))

        # What becomes of it

        def _use(self, surface, what, path=""):
            if what in (COPY, SAVE, BOTH):
                self.run_in_thread(
                    self._keep, surface, what in (COPY, BOTH), what in (SAVE, BOTH)
                )
            elif what == WORDS:
                self.run_in_thread(self._copy_words, surface)
            else:
                self.editors.append(
                    Editor(surface, path, self._extras(), self._on_editor)
                )

        def _extras(self):
            extras = {"words"} if picture_words.available() else set()
            return extras | ({"note"} if "notes" in self.plugins else set())

        def _open_file(self, path):
            """Thread."""
            surface = open_picture(path)
            if surface is not None:
                self.schedule_in_gtk_thread(self._use, surface, EDIT, path)

        def _on_editor(self, action, editor):
            if action == "closed":
                self.editors.remove(editor)
                return
            surface = editor.document.result()
            if action == "words":
                self.run_in_thread(self._copy_words, surface, editor)
            elif action == "note":
                self.run_in_thread(self._to_note, surface, editor)
            else:
                self.run_in_thread(
                    self._keep, surface, action == COPY, action == SAVE, editor
                )

        def _say(self, words, editor):
            """In the window of the picture, when it has one."""
            if editor is not None and editor in self.editors:
                editor.say(words)
            else:
                self._tell(words)

        def _keep(self, surface, copy, save, editor=None):
            """Thread: the picture as a file, on the clipboard, or both."""
            path = ""
            problem = ""
            try:
                if save:
                    os.makedirs(self.folder(), exist_ok=True)
                    path = model.new_path(self.folder(), datetime.now())
                    surface.write_to_png(path)
                if copy:
                    self._copy_picture(surface, path)
            except (OSError, subprocess.SubprocessError) as e:
                self.logger.error(f"Screenshot: not kept: {e}")
                problem = str(e)
            self.schedule_in_gtk_thread(self._kept, path, copy, problem, editor)

        def _kept(self, path, copied, problem, editor):
            if problem:
                self._say(
                    tr("The screenshot was not kept: {problem}", problem=problem),
                    editor,
                )
                return
            if editor is not None and editor in self.editors:
                editor.kept(path)
                editor.say(tr("Saved") if path else tr("Copied"))
            elif path:
                words = path
                if copied:
                    words += "\n" + tr("Copied to the clipboard.")
                self._tell(words, path, tr("Screenshot saved"))
            else:
                self._tell(tr("Copied to the clipboard."))

        @staticmethod
        def _in_a_file(surface, use):
            """Calls ``use(path)`` with a file that is gone afterwards."""
            handle, path = tempfile.mkstemp(suffix=".png", prefix="jfshell-shot-")
            os.close(handle)
            try:
                surface.write_to_png(path)
                return use(path)
            finally:
                os.unlink(path)

        def _copy_picture(self, surface, path):
            def copy(file):
                with open(file, "rb") as picture:
                    self._wl_copy("image/png", picture)

            copy(path) if path else self._in_a_file(surface, copy)

        @staticmethod
        def _wl_copy(kind, source):
            """wl-copy, since the panel may not copy without the keyboard."""
            subprocess.run(
                ["wl-copy", "--type", kind],
                stdin=source,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=True,
            )

        def _copy_words(self, surface, editor=None):
            """Thread."""
            try:
                words = self._in_a_file(surface, picture_words.read_words)
                if words:
                    with tempfile.TemporaryFile() as text:
                        text.write(words.encode())
                        text.seek(0)
                        self._wl_copy("text/plain;charset=utf-8", text)
                    first = " ".join(words.split())
                    first = first[:80] + ("…" if len(first) > 80 else "")
                    told = tr("Copied: {words}", words=first)
                else:
                    told = tr("There are no words in it")
            except (OSError, GLib.Error, subprocess.SubprocessError) as e:
                self.logger.error(f"Screenshot: words not read: {e}")
                told = tr("The words could not be read")
            self.schedule_in_gtk_thread(self._say, told, editor)

        def _to_note(self, surface, editor):
            """Thread. The file stays until the note has its own copy of it."""
            folder = tempfile.mkdtemp(prefix="jfshell-shot-")
            path = os.path.join(folder, "screenshot.png")
            surface.write_to_png(path)

            def add():
                try:
                    self.plugins["notes"].add_copied("", [path], "image")
                finally:
                    os.unlink(path)
                    os.rmdir(folder)
                editor.kept()
                self._say(tr("Saved as a note"), editor)

            self.schedule_in_gtk_thread(add)

    return ScreenshotPlugin
