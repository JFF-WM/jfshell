from src.shared.i18n import tr




def get_plugin_metadata(panel):
    import os
    from src.shared.plugin_schema import load_schema

    schema = load_schema(os.path.join(os.path.dirname(__file__), "notes.kdl"))

    id = "org.jfshell.plugin.notes"
    default_container = "top-panel-systray"
    container, id = panel.config_handler.get_plugin_container(default_container, id)

    return {
        "id": id,
        "name": "Notes",
        "version": "3.0.0",
        "enabled": True,
        "index": 1,
        "container": container,
        "deps": ["css_generator"],
        "description": schema.description,
    }


def get_plugin_class():
    """
    Returns the MenuNotes class with necessary imports scoped inside.
    """
    import asyncio
    import os
    import time

    from gi.repository import Gdk, Gio, GLib, Gtk

    from src.plugins.core._base import BasePlugin
    from src.shared import picture_words
    from src.shared.app_names import app_name
    from src.shared.backdrop import create_backdrop
    from src.shared.layer_keyboard import take_keyboard

    from . import _notes_dates as dates
    from . import _notes_glance_model as glance_model
    from . import _notes_text as notes_text
    from ._notes_alerts import NoteAlerts
    from ._notes_calendar import CalendarNotes
    from ._notes_capture import CaptureError, capture_area
    from ._notes_format import join_content, new_stamp, split_content
    from ._notes_glance import GlanceView
    from ._notes_images import EXTENSIONS, ImageStore
    from ._notes_manager import NotesManager, after_reminder, done_early, later_than
    from ._notes_quick import QuickNote
    from ._notes_videos import EXTENSIONS as VIDEO_EXTENSIONS
    from ._notes_videos import VideoPictures, is_video
    from src.plugins.extra.screen_recorder._stage import time_text
    from ._notes_window import (
        NO_REMINDER,
        NotesWindow,
        image_size_ok,
        reminder_fields,
        title_of,
    )

    SNOOZE_SECONDS = 600
    # The panel has enough to do while it starts.
    READ_DELAY = 25
    # Windows that were open before the panel are not "opened".
    SETTLE_SECONDS = 6
    COPIES_SHOWN = 8
    REFRESH_AFTER_TICK_MS = 1500
    GLANCE_SIZE = 1160, 776

    class MenuNotes(BasePlugin):
        """
        Stores notes and opens their windows. What the windows show and change is
        in ``_notes_window.py``, ``_notes_glance.py`` and ``_notes_quick.py``.

        Database work runs on the shared asyncio loop (another thread), so every
        widget is touched only from ``on_finish`` callbacks, which run in the GTK
        thread.
        """

        def __init__(self, panel_instance):
            super().__init__(panel_instance)

        def on_start(self):
            path = str(self.path_handler.get_data_path("db/notes/notes.db"))
            self.manager = NotesManager(path)
            self.images = ImageStore(os.path.join(os.path.dirname(path), "images"))
            self.video_pictures = VideoPictures(
                self.path_handler.get_cache_path("notes"),
                self.images.path,
                self.run_in_thread,
                self.schedule_in_gtk_thread,
                self._video_read,
            )
            self.alerts = NoteAlerts(self._on_alert, self.logger)
            self.notes, self.trash = [], []
            self.view = self.quick = None
            self.dialog = self.backdrop = None
            self.quick_window = self.quick_backdrop = None
            self.glance = self.glance_window = self.glance_backdrop = None
            self._busy_elsewhere = False
            self._loading = self._load_again = False
            # Saves run one after the other, the last one wins
            self._saving, self._unsaved = False, []
            # What the window stored last, by note
            self._own_texts = {}
            self._reading = False
            self._app = ""
            self._last_app = ""
            self._seen_windows = set()
            self._started = time.monotonic()
            self._tick_source = None

            self._create_button()
            self._add_actions()
            self.plugins["css_generator"].install_css("notes-dialog.css")
            self.calendar = CalendarNotes(
                lambda: self.plugins.get("calendar"),
                self.open_note,
                self.add_reminder,
                self.refresh_notes,
                self.logger,
            )
            self.reminder_timer_id = GLib.timeout_add_seconds(
                max(1, self.setting("reminder_check_interval")), self._check_reminders
            )
            self.run_in_async_task(self._tidy(), on_finish=self._tidied)
            if hasattr(self.ipc_server, "add_event_subscriber"):
                for event in ("view-mapped", "view-app-id-changed"):
                    self.ipc_server.add_event_subscriber(event, self._on_window)
                self.ipc_server.add_event_subscriber("view-focused", self._on_focused)

        def on_disable(self):
            if self.view is not None:
                self.view.save_now()
            self.calendar.close()
            self.alerts.close()
            GLib.source_remove(self.reminder_timer_id)
            if self._tick_source is not None:
                GLib.source_remove(self._tick_source)
                self._tick_source = None
            for name in ("show_searchbar", "notes", "note"):
                self.obj.remove_action(name)
            for name in (
                "dialog",
                "backdrop",
                "quick_window",
                "quick_backdrop",
                "glance_window",
                "glance_backdrop",
            ):
                window = getattr(self, name)
                if window is not None:
                    window.destroy()
                    setattr(self, name, None)

        def _add_actions(self):
            """``gapplication action org.jfshell note``, for key bindings."""
            for name, run in (
                ("notes", self.toggle_dialog),
                ("note", self.toggle_quick),
                ("show_searchbar", self._open_and_search),
            ):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", run)
                self.obj.add_action(action)

        def _open_and_search(self, *_):
            self.open_dialog()
            self.view.search.grab_focus()

        # The windows

        def _create_button(self):
            self.button_notes = Gtk.Button()
            self.button_notes.add_css_class("panel-button")
            self.button_notes.add_css_class("notes-menubutton")
            self.button_notes.set_child(
                Gtk.Image.new_from_icon_name(
                    self.gtk_helper.icon_exist(
                        self.setting("main_icon"), self.setting("fallback_main_icons")
                    )
                )
            )
            self.gtk_helper.add_cursor_effect(self.button_notes)
            self.button_notes.connect("clicked", self.toggle_dialog)
            self.main_widget = (self.button_notes, "append")

        def toggle_dialog(self, *_):
            if self.dialog is not None and self.dialog.get_visible():
                self.close_dialog()
            elif self.glance_window is not None and self.glance_window.get_visible():
                self.close_glance()
            elif self.setting("overview"):
                self.open_glance()
            else:
                self.open_dialog()

        def open_dialog(self):
            if self._busy_elsewhere:
                return
            self._app = self._app_in_use()
            self.close_quick()
            self.close_glance()
            if self.dialog is None:
                self.view = NotesWindow(self)
                self.dialog, self.backdrop = self._layer_window(
                    "JFShell-Notes", self.view, self.close_dialog, self._on_key
                )
                self.dialog.set_default_size(
                    self.setting("dialog_width"), self.setting("dialog_height")
                )
            if not self.dialog.get_visible():
                self.view.search.set_text("")
                self.view.update(self.notes, self.trash)
            self.backdrop.set_visible(True)
            self.dialog.present()
            self.refresh_notes()

        def close_dialog(self, *_):
            if self.dialog is not None:
                self.view.save_now()
                self.dialog.set_visible(False)
                self.backdrop.set_visible(False)
            return True

        def open_glance(self):
            """What comes next, a list and the last notes, as tiles."""
            if self._busy_elsewhere:
                return
            self.close_quick()
            self.close_dialog()
            if self.glance_window is None:
                self.glance = GlanceView(self)
                self.glance_window, self.glance_backdrop = self._layer_window(
                    "JFShell-Notes-Overview",
                    self.glance,
                    self.close_glance,
                    self._on_glance_key,
                    "notes-dim-backdrop",
                    keep_keys=True,
                )
            areas = [m.get_geometry() for m in Gdk.Display.get_default().get_monitors()]
            width, height = GLANCE_SIZE
            self.glance.set_size_request(
                min([width, *(int(area.width * 0.94) for area in areas)]),
                min([height, *(int(area.height * 0.9) for area in areas)]),
            )
            self.glance.update(self.notes)
            self.glance_backdrop.set_visible(True)
            self.glance_window.present()
            self.glance.start()
            self.refresh_notes()

        def close_glance(self, *_):
            if self.glance_window is not None:
                self.glance_window.set_visible(False)
                self.glance_backdrop.set_visible(False)
            return True

        def _on_glance_key(self, _controller, key, _code, _state):
            if key == Gdk.KEY_Escape:
                self.close_glance()
                return True
            return False

        def new_empty(self):
            self.open_dialog()
            if self.view is not None:
                self.view.new_note()

        def new_capture(self):
            self.new_empty()
            if self.view is not None:
                self.capture()

        def new_images(self):
            self.new_empty()
            if self.view is not None:
                self.choose_images()

        def new_recording(self):
            self.new_empty()
            if self.view is not None:
                self.record()

        def open_note(self, note_id):
            self.open_dialog()
            if self.view is not None:
                self.view.open_note(note_id)

        def _layer_window(
            self, name, child, close, on_key, ground="notes-backdrop", keep_keys=False
        ):
            """A window over the others that closes with a click beside it."""
            window = Gtk.Window(child=child)
            window.add_css_class("notes-window")
            # The theme's opaque ground would show behind the round corners.
            window.remove_css_class("background")
            shell = self.layer_shell
            shell.init_for_window(window)
            shell.set_namespace(window, name)
            # Above the backdrop, however late that one is mapped again.
            shell.set_layer(window, shell.Layer.OVERLAY)
            if keep_keys:
                shell.set_keyboard_mode(window, shell.KeyboardMode.EXCLUSIVE)
            else:
                take_keyboard(shell, window)
            window.connect("close-request", close)
            keys = Gtk.EventControllerKey()
            keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", on_key)
            window.add_controller(keys)
            return window, create_backdrop(
                shell, f"{name}-Backdrop", ground, close
            )

        def _on_key(self, _controller, key, _code, state):
            control = bool(state & Gdk.ModifierType.CONTROL_MASK)
            if self.view.on_key(key, control):
                return True
            if key == Gdk.KEY_Escape:
                self.close_dialog()
                return True
            return False

        def toggle_quick(self, *_):
            if self.quick_window is not None and self.quick_window.get_visible():
                self.close_quick()
            else:
                self.open_quick()

        def add_reminder(self, day=None):
            """The quick line with the date of ``day`` in it."""
            self.open_quick(dates.date_words(day) if day else "")

        def open_quick(self, date_words=""):
            if self._busy_elsewhere:
                return
            app = self._app_in_use()
            self.close_dialog()
            self.close_glance()
            if self.quick_window is None:
                self.quick = QuickNote(self.add_line, self.close_quick)
                self.quick_window, self.quick_backdrop = self._layer_window(
                    "JFShell-Quick-Note", self.quick, self.close_quick, self._on_quick_key
                )
            self.quick_backdrop.set_visible(True)
            self.quick_window.present()
            self.quick.start(app, date_words)

        def close_quick(self, *_):
            if self.quick_window is not None:
                self.quick_window.set_visible(False)
                self.quick_backdrop.set_visible(False)
            return True

        def _on_quick_key(self, _controller, key, _code, _state):
            if key == Gdk.KEY_Escape:
                self.close_quick()
                return True
            return False

        def add_line(self, title, fields):
            self._then_refresh(
                self.manager.add_note(join_content(new_stamp(), title), "", **fields)
            )

        def add_task(self, text):
            """An item at the end of the list of the overview, or of a new one."""
            found = dates.find_date(text)
            reminder = reminder_fields(found) if found and found.sure else {}
            note = glance_model.main_list(self.notes)
            if note is None:
                stored = self.manager.add_note(
                    join_content(new_stamp(), tr("Tasks")), f"- [ ] {text}", **reminder
                )
            else:
                stored = self.manager.rewrite(
                    note.id,
                    lambda stored: glance_model.add_item(stored, text),
                    **({} if note.next_reminder else reminder),
                )
            self._then_refresh(stored)

        def _tell(self, text):
            """In the window when it is open, else as a notification."""
            if self.dialog is not None and self.dialog.get_visible():
                self.view.say(text)
            else:
                self.notify_send(title=tr("Notes"), message=text, icon="alarm-symbolic")

        # Loading

        def _then_refresh(self, coroutine, then=None):
            def finished(result):
                if then:
                    then(result)
                self.refresh_notes()

            self.run_in_async_task(coroutine, on_finish=finished)

        def refresh_notes(self):
            """Reloads the notes; at most one load runs, extra requests coalesce."""
            if self._loading:
                self._load_again = True
                return
            self._loading, self._load_again = True, False
            self.run_in_async_task(self._load(), on_finish=self._loaded)

        async def _load(self):
            try:
                return await self.manager.get_notes(), await self.manager.get_trash()
            except Exception as e:
                self.logger.error(f"Notes: load failed: {e}")
                return None

        def _loaded(self, found):
            self._loading = False
            if self._load_again:
                self.refresh_notes()
                return
            if found is None:
                return
            self.notes, self.trash = found
            self.calendar.update(self.notes)
            if self.view is not None:
                self.view.update(self.notes, self.trash)
            if self.glance_window is not None and self.glance_window.get_visible():
                self.glance.update(self.notes)

        async def _tidy(self):
            """Empties what was in the trash for long; returns the images in use."""
            try:
                before = int(time.time()) - self.trash_days() * 86400
                await self.manager.delete_trashed(before)
                return await self.manager.file_names()
            except Exception as e:
                self.logger.error(f"Notes: could not tidy up: {e}")
                return None

        def _tidied(self, in_use):
            if in_use is not None and self.view is None:
                self.images.prune(in_use)
            self.refresh_notes()
            GLib.timeout_add_seconds(
                READ_DELAY, lambda: (self._read_images(), False)[1]
            )

        # What the window asks for

        def trash_days(self):
            return max(1, self.setting("trash_days"))

        def image_path(self, name):
            return self.images.path(name)

        def picture_path(self, name):
            """What to show of an image or a video, "" while there is nothing."""
            if is_video(name):
                return self.video_pictures.get(name).picture or ""
            return self.images.path(name)

        def video_length(self, name):
            seconds = self.video_pictures.get(name).seconds
            return "" if seconds is None else time_text(seconds)

        def _video_read(self):
            if self.view is not None:
                self.view.pictures_changed()
            if self.glance_window is not None and self.glance_window.get_visible():
                self.glance.update(self.notes)

        def save_note(self, note_id, title, text, files, fields):
            """Stores what was written; ``note_id`` None makes a new note."""
            if self._saving:
                # A draft that is being stored has no number yet.
                waiting = [s for s in self._unsaved if s[0] != note_id]
                self._unsaved = [*waiting, (note_id, title, text, files, fields)]
                return
            self._saving = True
            old = next((n for n in self.notes if n.id == note_id), None)
            stamp = split_content(old.content)[0] if old else new_stamp()
            content = join_content(stamp, title) or " "
            images = [name for name in files if not is_video(name)]
            videos = [name for name in files if is_video(name)]

            async def store():
                if note_id is None:
                    return await self.manager.add_note(
                        content, text, images, videos=videos, **fields
                    )
                now = await self.manager.get_note(note_id)
                known = [(content, text), self._own_texts.get(note_id)]
                if old is not None:
                    known.append((old.content, old.description))
                if now is not None and (now.content, now.description) not in known:
                    # Written on the phone meanwhile: both stay.
                    stamp, theirs = split_content(now.content)
                    await self.manager.add_note(
                        join_content(
                            stamp, tr("{theirs} (phone)", theirs=theirs).strip()
                        ),
                        now.description,
                    )
                self._own_texts[note_id] = content, text
                await self.manager.update(
                    note_id,
                    content=content,
                    description=text,
                    images=images,
                    videos=videos,
                )
                return note_id

            def stored(new_id):
                self._saving = False
                self.view.on_saved(new_id, was_draft=note_id is None)
                if self._unsaved:
                    late_id, *rest = self._unsaved.pop(0)
                    self.save_note(new_id if late_id is None else late_id, *rest)
                    return
                self.refresh_notes()
                if images:
                    self._read_images()

            self.run_in_async_task(store(), on_finish=stored)

        def update_note(self, note_id, **fields):
            self._then_refresh(self.manager.update(note_id, **fields))

        def set_item_done(self, note_id, item, done):
            note = next((n for n in self.notes if n.id == note_id), None)
            if note is None:
                return
            text = notes_text.set_done(note.description, item.line, done)
            # The next tick in the same note starts from this one.
            self.notes = [
                n._replace(description=text) if n.id == note_id else n for n in self.notes
            ]

            def later(_result):
                if self._tick_source is not None:
                    GLib.source_remove(self._tick_source)
                self._tick_source = GLib.timeout_add(REFRESH_AFTER_TICK_MS, refresh)

            def refresh():
                self._tick_source = None
                self.refresh_notes()
                return False

            self.run_in_async_task(
                self.manager.rewrite(
                    note_id, lambda stored: notes_text.tick(stored, item, done)
                ),
                on_finish=later,
            )

        def trash_notes(self, note_ids):
            def undo():
                self.restore_notes(note_ids)

            self._then_refresh(self.manager.trash(note_ids, int(time.time())))
            self.view.say(tr("Moved to the trash"), undo)

        def restore_notes(self, note_ids):
            self._then_refresh(self.manager.restore(note_ids))

        def empty_trash(self):
            self._then_refresh(
                self.manager.delete_trashed(int(time.time())), self._remove_files
            )

        def _remove_files(self, names):
            self.images.remove(names)
            self.video_pictures.remove(filter(is_video, names))

        def copy_text(self, text):
            Gdk.Display.get_default().get_clipboard().set(text)

        def open_file(self, path):
            # The window would cover the viewer or the player.
            self.close_dialog()
            try:
                uri = Gio.File.new_for_path(path).get_uri()
                Gio.AppInfo.launch_default_for_uri(uri, None)
            except GLib.Error as e:
                self.logger.error(f"Notes: could not open {path}: {e}")

        # Images

        def add_image_file(self, path):
            """Copies an image or a video into the note on the page. False: it is
            neither."""
            if path and is_video(path) and os.path.isfile(path):
                self._keep_videos([path], self.view.page)
                return True
            if not path or not path.lower().endswith(EXTENSIONS):
                return False
            if not image_size_ok(path):
                return False
            try:
                self.view.add_image(self.images.add(path))
            except OSError as e:
                self.logger.error(f"Notes: could not attach {path}: {e}")
                return False
            return True

        def add_files(self, files):
            added = [self.add_image_file(file.get_path()) for file in files]
            if not all(added):
                self.view.say(tr("Only images and videos can be added"))
            return any(added)

        def _add_png(self, data):
            name = self.images.new_name(".png")
            with open(self.images.path(name), "wb") as file:
                file.write(data)
            self.view.add_image(name)

        def _step_aside(self):
            """Hides the window for something it would cover."""
            self._busy_elsewhere = True
            self.dialog.set_visible(False)
            self.backdrop.set_visible(False)

        def _step_back(self):
            self._busy_elsewhere = False
            if self.dialog is not None:
                self.backdrop.set_visible(True)
                self.dialog.present()

        def choose_images(self):
            images = Gtk.FileFilter()
            images.set_name(tr("Images and videos"))
            for extension in EXTENSIONS + VIDEO_EXTENSIONS:
                images.add_suffix(extension[1:])
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(images)
            chooser = Gtk.FileDialog(title=tr("Add images or videos"), filters=filters)
            self._step_aside()

            def chosen(dialog, result):
                self._step_back()
                try:
                    files = list(dialog.open_multiple_finish(result))
                except GLib.Error as e:
                    if not e.matches(
                        Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED
                    ):
                        self.logger.error(f"Notes: file chooser failed: {e}")
                    return
                if self.view is not None:
                    self.add_files(files)

            chooser.open_multiple(None, None, chosen)

        def capture(self):
            """An area of the screen into the note."""
            self._step_aside()

            def work():
                # The window has to be gone from the frozen screen.
                time.sleep(0.25)
                try:
                    picture = capture_area(
                        lambda: self.schedule_in_gtk_thread(self._step_back)
                    )
                    result = picture, None
                except CaptureError as e:
                    result = None, str(e)
                except Exception as e:
                    self.logger.error(f"Notes: no screenshot: {e}")
                    result = None, tr("The screenshot did not work")
                self.schedule_in_gtk_thread(done, *result)

            def done(data, error):
                if self._busy_elsewhere:
                    self._step_back()
                if self.view is None:
                    return
                if data:
                    self._add_png(data)
                elif error:
                    self.view.say(error)

            self.run_in_thread(work)

        # Videos

        def record(self):
            """Records the screen into the note on the page. The windows can be
            used meanwhile, the video still goes to this note."""
            recorder = self.plugins.get("screen_recorder")
            if recorder is None:
                self.view.say(tr("Turn on the Screen Recorder plugin first"))
                return
            page = self.view.page

            def recorded(files):
                if files:
                    self._keep_videos(files, page, move=True)
                elif self.view is not None and self.view.page is page:
                    self.open_dialog()

            problem = recorder.record_for(recorded)
            if problem:
                self.view.say(problem)
                return
            self.close_dialog()

        def _keep_videos(self, paths, page, move=False):
            """Puts videos in the note of ``page``. They can be big, so another
            thread copies them."""

            def work():
                names = []
                for path in paths:
                    try:
                        names.append(self.images.add(path, move))
                    except (OSError, ValueError) as e:
                        self.logger.error(f"Notes: could not attach {path}: {e}")
                self.schedule_in_gtk_thread(done, names)

            def done(names):
                if len(names) < len(paths):
                    self._tell(tr("Could not save the video"))
                if names:
                    self._attach(names, page, show=move)

            self.run_in_thread(work)

        def _attach(self, names, page, show):
            """``show`` opens the note, unless another one is being used."""
            view = self.view
            if view is not None and view.page is page:
                for name in names:
                    view.add_image(name)
                if show:
                    self.open_dialog()
                return

            async def store():
                note_id = page.note_id
                if note_id is None or not await self.manager.add_videos(note_id, names):
                    note_id = await self.manager.add_note(
                        join_content(new_stamp(), "") or " ", videos=names
                    )
                return note_id, await self._load()

            def stored(result):
                note_id, found = result
                if found is not None:
                    self.notes, self.trash = found
                if show and not (self.dialog is not None and self.dialog.get_visible()):
                    self.open_note(note_id)
                else:
                    self.refresh_notes()

            self.run_in_async_task(store(), on_finish=stored)

        def paste_image(self):
            """Ctrl+V with an image or image files; False leaves it to the text."""
            clipboard = Gdk.Display.get_default().get_clipboard()
            formats = clipboard.get_formats()
            kinds = formats.get_mime_types() or []
            focus = self.dialog.get_focus()

            if formats.contain_gtype(Gdk.FileList) or "text/uri-list" in kinds:

                def files_read(source, result):
                    try:
                        files = source.read_value_finish(result).get_files()
                    except GLib.Error:
                        files = []
                    if not any([self.add_image_file(f.get_path()) for f in files]):
                        if focus is not None:
                            focus.activate_action("clipboard.paste", None)

                clipboard.read_value_async(
                    Gdk.FileList, GLib.PRIORITY_DEFAULT, None, files_read
                )
                return True

            has_text = any(kind.startswith("text/plain") for kind in kinds)
            has_image = formats.contain_gtype(Gdk.Texture) or any(
                kind.startswith("image/") for kind in kinds
            )
            if has_text or not has_image:
                return False

            def texture_read(source, result):
                try:
                    texture = source.read_texture_finish(result)
                except GLib.Error as e:
                    self.logger.error(f"Notes: could not paste image: {e}")
                    return
                if texture is not None:
                    self._add_png(texture.save_to_png_bytes().get_data())

            clipboard.read_texture_async(None, texture_read)
            return True

        def _read_images(self):
            """Finds the words in images that were not read yet, for the search."""
            if self._reading or not picture_words.available():
                return
            self._reading = True
            self.run_in_async_task(
                self._read_unread(), on_finish=lambda _: setattr(self, "_reading", False)
            )

        async def _read_unread(self):
            loop, tried = asyncio.get_running_loop(), set()
            while True:
                unread = next(
                    (
                        (note.id, name)
                        for note in await self.manager.get_notes()
                        for name in note.images
                        if name not in note.words and name not in tried
                    ),
                    None,
                )
                if unread is None:
                    return
                note_id, name = unread
                tried.add(name)
                try:
                    words = await loop.run_in_executor(
                        None, picture_words.read_words, self.images.path(name)
                    )
                except Exception as e:
                    self.logger.warning(f"Notes: image not read: {e}")
                    words = ""
                await self.manager.set_words(note_id, name, words)
                if words:
                    self.schedule_in_gtk_thread(self.refresh_notes)

        # The clipboard plugin

        def recent_copies(self, show):
            """Calls ``show([(words, text, paths)])`` with the last copies."""
            clipboard = self.plugins.get("clipboard_client")
            server = getattr(clipboard, "server", None)
            if server is None:
                show([])
                return

            def read(clips):
                clips = [c for c in clips if not c.secret]
                clips.sort(key=lambda c: c.time or 0, reverse=True)
                show(
                    [
                        (self._copy_words(c), c.content, c.paths)
                        for c in clips[:COPIES_SHOWN]
                    ]
                )

            self.run_in_async_task(server.get_items(), on_finish=read)

        @staticmethod
        def _copy_words(clip):
            if clip.kind == "image":
                words = " ".join(clip.words.split())
                return tr("Image: {words}", words=words) if words else tr("Image")
            return clip.label or notes_text.preview(clip.shown)

        def add_copied(self, content, paths, kind):
            """The clipboard plugin saves an entry as a note."""
            images = []
            if kind == "image":
                try:
                    images = [self.images.add(paths[0])]
                except (OSError, ValueError) as e:
                    self.logger.error(f"Notes: could not keep the image: {e}")
                    self._tell(tr("Could not save the image"))
                    return
                title, text = "", ""
            else:
                title, text = notes_text.split_first_line(
                    "\n".join(paths) if paths else content
                )

            def saved(_note_id):
                self._tell(
                    tr("Saved as a note: {title}", title=title)
                    if title
                    else tr("Saved as a note")
                )
                self._read_images()

            self._then_refresh(
                self.manager.add_note(
                    join_content(new_stamp(), title), notes_text.to_stored(text), images
                ),
                saved,
            )

        # Apps

        def _app_in_use(self):
            """The app with the keyboard, or that had it before the panel."""
            window = self.ipc.get_focused_window()
            app = window.get("app_id") if window else self._last_app
            return app if app and app != "nil" else ""

        def target_app(self):
            return self._app

        def open_apps(self):
            """App ids of the open windows, the one in use first."""
            apps = [self._app] if self._app else []
            for window in self.ipc.list_windows() or []:
                app = window.get("app_id")
                if app and app != "nil" and app not in apps:
                    apps.append(app)
            return apps[:10]

        def _on_focused(self, message):
            view = message.get("view") or {}
            self._last_app = view.get("app-id") or view.get("app_id") or ""

        def _on_window(self, message):
            """A window opened: do its notes have something to say?"""
            view = message.get("view") or {}
            window_id = view.get("id")
            app = view.get("app-id") or view.get("app_id")
            if not app or app == "nil" or window_id in self._seen_windows:
                return
            self._seen_windows.add(window_id)
            if time.monotonic() - self._started >= SETTLE_SECONDS:
                self.schedule_in_gtk_thread(self._show_app_notes, app, window_id)

        def _show_app_notes(self, app, window_id):
            notes = [note for note in self.notes if note.app == app]
            if not notes or not self.setting("app_notes"):
                return
            others = [
                w
                for w in self.ipc.list_windows() or []
                if w.get("app_id") == app and w.get("id") != window_id
            ]
            if others:
                # Only when the app opens, not for each of its windows
                return
            for note in notes:
                self.alerts.send(
                    note.id,
                    f"{title_of(note)}",
                    self._alert_text(note)
                    or tr("Your note for {app_name}", app_name=app_name(app)),
                    [("open", tr("Open"))],
                )

        # Reminders

        @staticmethod
        def _alert_text(note):
            text = notes_text.to_shown(note.description).strip()
            return text if len(text) <= 400 else text[:400] + "…"

        def _check_reminders(self):
            self.run_in_async_task(self._take_due(), on_finish=self._remind)
            return True

        async def _take_due(self):
            """The notes whose time has come, moved on to their next time."""
            now = int(time.time())
            due = await self.manager.get_due_reminders(now)
            for note in due:
                await self.manager.update(note.id, **after_reminder(note, now))
            return due, await self.manager.last_change()

        def _remind(self, found):
            due, last_change = found
            for note in due:
                self.alerts.send(
                    note.id,
                    title_of(note),
                    self._alert_text(note),
                    [
                        ("done", tr("Done")),
                        ("snooze", tr("In 10 minutes")),
                        ("open", tr("Open")),
                    ],
                    urgent=True,
                )
            if last_change != max((n.changed for n in self.notes + self.trash), default=0):
                # Also what the phone changed
                self.refresh_notes()

        def _on_alert(self, note_id, key):
            if key in ("open", "default"):
                self.open_note(note_id)
            elif key == "snooze":
                self.update_note(note_id, snooze_at=int(time.time()) + SNOOZE_SECONDS)
            elif key == "done":
                self._finish(note_id)

        # For the live spot of the panel

        note_title = staticmethod(title_of)
        when = staticmethod(dates.describe)

        def notes_for(self, app):
            """The notes that belong to an app."""
            return [note for note in self.notes if note.app == app]

        def new_note_for(self, app):
            """The window on an empty note that shows when ``app`` opens."""
            self.open_dialog()
            if self.view is not None:
                self.view.new_note(app)

        def finish_early(self, note_id, when):
            """Done before its time came."""
            note = next((n for n in self.notes if n.id == note_id), None)
            if note is None:
                return
            if note.repeat or note.remind_remaining > 1:
                self.update_note(note_id, **done_early(note, when))
            else:
                self._finish(note_id)

        def postpone(self, note_id, when):
            note = next((n for n in self.notes if n.id == note_id), None)
            if note is not None:
                self.update_note(note_id, **later_than(note, when, SNOOZE_SECONDS))

        def _finish(self, note_id):
            """Done: ends a reminder that has no next day, and ticks the item
            that named the time."""
            note = next((n for n in self.notes if n.id == note_id), None)
            if note is None:
                return
            fields = {"snooze_at": 0} if note.repeat else dict(NO_REMINDER)
            timed = [
                item
                for item in notes_text.items(note.description)
                if not item.done and dates.find_date(item.text)
            ]
            if len(timed) == 1 and not note.repeat:
                fields["description"] = notes_text.set_done(
                    note.description, timed[0].line, True
                )
            self.update_note(note_id, **fields)

        def about(self):
            """
            Notes with checklists, tags and images, reminders that understand
            dates, and a bar to write one line down.
            """
            return self.about.__doc__

    return MenuNotes
