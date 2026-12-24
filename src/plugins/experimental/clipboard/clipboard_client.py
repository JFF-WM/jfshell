from src.shared.i18n import tr




def get_plugin_metadata(_):
    """
    Returns the metadata for the Clipboard Client plugin.
    """
    about = (
        "The clipboard history: search it by word, app or kind, change an entry "
        "and paste it straight into the app you were in."
    )
    return {
        "id": "org.jfshell.plugin.clipboard",
        "name": "Clipboard Client",
        "version": "3.0.0",
        "enabled": True,
        "container": "top-panel-systray",
        "index": 5,
        "deps": ["clipboard_server", "css_generator"],
        "description": about,
    }


def get_plugin_class():
    """
    Returns the ClipboardClient class with necessary imports scoped inside.
    """
    import mimetypes
    import os
    import shutil
    import subprocess

    from gi.repository import Gdk, Gio, GLib, Gtk

    from src.plugins.core._base import BasePlugin
    from src.shared.app_names import app_name
    from src.shared.backdrop import create_backdrop
    from src.shared.layer_keyboard import take_keyboard

    from . import _clipboard_helpers as clips
    from ._clipboard_detail import Detail, make_button
    from ._clipboard_rows import ICONS, QUICK_KEYS, Row
    from .clipboard_server import get_plugin_class as get_server_class

    PINNED = "pinned"
    FILTERS = (
        (None, tr("All"), "clipboard"),
        (PINNED, tr("Pinned"), "pin"),
        (clips.LINK, tr("Links"), ICONS[clips.LINK]),
        (clips.IMAGE, tr("Images"), ICONS[clips.IMAGE]),
        (clips.CODE, tr("Code"), ICONS[clips.CODE]),
        (clips.COLOR, tr("Colors"), "palette"),
        (clips.FILES, tr("Files"), ICONS[clips.FILES]),
    )
    # Paste once the window has the keyboard again: looked at this often (ms),
    # asked for after so many looks, given up after so many.
    LOOK_MS, ASK_AFTER, GIVE_UP_AFTER = 30, 6, 40
    # An app needs time to fetch an entry before the next one replaces it.
    NEXT_TEXT_MS, NEXT_IMAGE_MS = 300, 800

    class ClipboardClient(BasePlugin):
        """The panel button, the window, and pasting."""

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.panel = panel_instance

        def on_start(self):
            self.server = get_server_class()(self.panel)
            self.server.on_change = lambda: self.schedule_in_gtk_thread(
                self._on_history_changed
            )
            self.dialog = None
            self.backdrop = None
            self.clips = []
            self.rows = {}
            # Ids of the marked entries, in the order they were marked
            self.marked = []
            self.marking = False
            self.kind = None
            self.selected_id = None
            # The window that gets what is pasted
            self.target = None
            self._last_window = None
            self._tick_source = None
            self._loading = False
            self._load_again = False

            self._create_button()
            self.run_in_async_task(self.server.start())
            self.plugins["css_generator"].install_css("clipboard-dialog.css")
            self._add_action()
            if hasattr(self.ipc_server, "add_event_subscriber"):
                self.ipc_server.add_event_subscriber("view-focused", self._on_focused)

        def _add_action(self):
            """``gapplication action org.jfshell clipboard``, for a key binding."""
            action = Gio.SimpleAction.new("clipboard", None)
            action.connect("activate", self.toggle_dialog)
            self.obj.add_action(action)

        def _on_focused(self, message):
            self._last_window = message.get("view")

        def on_disable(self):
            self.obj.remove_action("clipboard")
            self.server.on_disable()
            self._stop_tick()
            for name in ("dialog", "backdrop"):
                window = getattr(self, name)
                if window is not None:
                    window.destroy()
                    setattr(self, name, None)

        # The window

        def _create_button(self):
            self.main_icon = self.setting(["main_icon"])
            self.button_clipboard = Gtk.Button()
            self.button_clipboard.add_css_class("panel-button")
            self.button_icon = Gtk.Image.new_from_icon_name(
                self.gtk_helper.icon_exist(self.main_icon)
            )
            self.button_clipboard.set_child(self.button_icon)
            self.gtk_helper.add_cursor_effect(self.button_clipboard)
            self.button_clipboard.connect("clicked", self.toggle_dialog)
            self.main_widget = (self.button_clipboard, "append")

        def toggle_dialog(self, *_):
            if self.dialog is not None and self.dialog.get_visible():
                self.close_dialog()
            else:
                self.open_dialog()

        def open_dialog(self):
            self.target = self._find_target()
            if self.dialog is None:
                self._build_dialog()
            self.selected_id = None
            self.marked = []
            self._set_marking(False)
            self.kind = None
            self._update_filters()
            self.search.set_text("")
            self.list_scroller.get_vadjustment().set_value(0)
            self.reload()
            self.backdrop.set_visible(True)
            self.dialog.present()
            self._stop_tick()
            self._tick_source = GLib.timeout_add_seconds(1, self._tick)

        def close_dialog(self, *_):
            self._stop_tick()
            if self.dialog is not None:
                self.dialog.set_visible(False)
                self.backdrop.set_visible(False)
                self.detail.set_clip(None)
            return True

        def _stop_tick(self):
            if self._tick_source is not None:
                GLib.source_remove(self._tick_source)
                self._tick_source = None

        def _tick(self):
            for row in self.rows.values():
                row.tick()
            return True

        def _build_dialog(self):
            window = Gtk.Window()
            window.add_css_class("clipboard-dialog")
            # The theme's `background` class paints an opaque rectangle behind the
            # window, which shows as square corners around the rounded dialog.
            window.remove_css_class("background")
            window.set_default_size(
                self.setting(["client", "dialog_width"]),
                self.setting(["client", "dialog_height"]),
            )

            # No anchor: layer-shell centers the surface on the output.
            shell = self.layer_shell
            shell.init_for_window(window)
            shell.set_namespace(window, "JFShell-Clipboard")
            # Above the backdrop, however late that one is mapped again.
            shell.set_layer(window, shell.Layer.OVERLAY)
            take_keyboard(shell, window)

            window.connect("close-request", self.close_dialog)
            keys = Gtk.EventControllerKey()
            keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", self._on_key_pressed)
            window.add_controller(keys)

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            root.add_css_class("clipboard-dialog-box")
            root.set_overflow(Gtk.Overflow.HIDDEN)
            root.append(self._build_top())
            body = Gtk.Box(vexpand=True)
            body.append(self._build_list())
            self.detail = Detail(self, self.setting(["client", "preview_max_chars"]))
            body.append(self.detail)
            root.append(body)
            window.set_child(root)
            # Letters go to the search wherever the keyboard is.
            self.search.set_key_capture_widget(window)

            self.dialog = window
            self.backdrop = create_backdrop(
                shell,
                "JFShell-Clipboard-Backdrop",
                "clipboard-backdrop",
                self.close_dialog,
            )

        def _build_top(self):
            top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            top.add_css_class("clipboard-dialog-top")

            line = Gtk.Box(spacing=8)
            self.search = Gtk.SearchEntry(
                placeholder_text=tr("Search text, apps, words in pictures"),
                hexpand=True,
            )
            self.search.add_css_class("clipboard-dialog-search")
            self.search.connect("search-changed", self._on_search_changed)
            line.append(self.search)
            css = "clipboard-dialog-button"
            self.private_button = make_button(
                "", self.toggle_private, "eye-off", tr("Private: save nothing"), css
            )
            self.mark_button = make_button(
                "",
                lambda: self._set_marking(not self.marking),
                "select-all",
                tr("Mark several (Ctrl+click)"),
                css,
            )
            self.clear_button = make_button(
                "", self._ask_clear, "trash", tr("Clear the history"), css
            )
            for button in (
                self.private_button,
                self.mark_button,
                self.clear_button,
                make_button("", self.close_dialog, "x", tr("Close (Esc)"), css),
            ):
                line.append(button)
            top.append(line)

            self.filters = {}
            row = Gtk.Box(spacing=5)
            for kind, name, icon in FILTERS:
                button = make_button(
                    name,
                    lambda k=kind: self._set_kind(k),
                    icon,
                    css="clipboard-dialog-filter",
                )
                self.filters[kind] = button
                row.append(button)
            top.append(row)
            return top

        def _build_list(self):
            self.list_scroller = Gtk.ScrolledWindow(
                hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True
            )
            self.list_scroller.set_size_request(300, -1)
            self.list_scroller.add_css_class("clipboard-dialog-list")
            self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
            # A click shows the entry, a double click pastes it.
            self.listbox.set_activate_on_single_click(False)
            self.listbox.add_css_class("clipboard-dialog-listbox")
            self.listbox.set_filter_func(self._is_shown)
            self.listbox.set_header_func(self._set_header)
            self.listbox.connect("row-selected", self._on_row_selected)
            self.listbox.connect("row-activated", lambda *_: self.paste_shown())
            self.list_scroller.set_child(self.listbox)
            return self.list_scroller

        def _ask_clear(self):
            count = sum(not clip.pinned for clip in self.clips)
            popover = Gtk.Popover()
            popover.set_parent(self.clear_button)
            popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.add_css_class("clipboard-dialog-menu")
            box.append(
                Gtk.Label(
                    label=tr("Forget {count} entries?\nPinned ones stay.", count=count)
                    if count
                    else tr("Only pinned entries are left."),
                    xalign=0,
                )
            )
            if count:

                def clear():
                    popover.popdown()
                    self._then_reload(self.server.clear_all())

                box.append(make_button(tr("Forget them"), clear, "trash"))
            popover.set_child(box)
            popover.popup()

        def toggle_private(self):
            self.server.private = not self.server.private
            on = self.server.private
            (
                self.private_button.add_css_class
                if on
                else self.private_button.remove_css_class
            )("on")
            words = (
                tr("Private is on: nothing is saved")
                if on
                else tr("Private: save nothing")
            )
            self.private_button.set_tooltip_text(words)
            self.button_icon.set_from_icon_name(
                "tabler-eye-off-symbolic"
                if on
                else self.gtk_helper.icon_exist(self.main_icon)
            )
            self.button_clipboard.set_tooltip_text(words if on else None)
            self._show_selected()

        # The list

        def _on_history_changed(self):
            if self.dialog is not None and self.dialog.get_visible():
                # Not while a changed text would be lost
                if self.detail.editing or self.detail.changed:
                    self._load_again = True
                else:
                    self.reload()

        def _then_reload(self, coroutine):
            self.run_in_async_task(coroutine, lambda _: self.reload())

        def reload(self):
            """Reads the history again and draws the list."""
            if self._loading:
                self._load_again = True
                return
            self._loading = True
            self._load_again = False
            self.run_in_async_task(self._read(), self._loaded)

        async def _read(self):
            try:
                return await self.server.get_items()
            except Exception as e:
                self.logger.error(f"Clipboard: history not read: {e}")
                return None

        def _loaded(self, found):
            self._loading = False
            if self.dialog is None or found is None:
                return
            if self._load_again:
                self.reload()
                return
            self.clips = found
            known = {clip.id for clip in found}
            self.marked = [i for i in self.marked if i in known]
            old = [row.clip.id for row in self._shown_rows()]
            place = old.index(self.selected_id) if self.selected_id in old else None
            scroll = self.list_scroller.get_vadjustment().get_value()

            size = self.setting(["client", "row_thumbnail_size"])
            length = self.setting(["client", "preview_text_length"])
            self.rows = {}
            self.listbox.remove_all()
            for clip in found:
                row = Row(clip, self.app_name(clip.app), size, length)
                click = Gtk.GestureClick(button=0)
                click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
                click.connect("pressed", self._on_row_pressed, row)
                row.add_controller(click)
                self.rows[clip.id] = row
                self.listbox.append(row)

            shown = self._shown_rows()
            row = self.rows.get(self.selected_id)
            if row not in shown:
                row = (
                    shown[min(place, len(shown) - 1)]
                    if shown and place is not None
                    else self._first()
                )
            self.listbox.select_row(row)
            self._update_badges()
            self._show_selected()
            GLib.idle_add(self._restore_scroll, scroll)

        def _restore_scroll(self, value):
            self.list_scroller.get_vadjustment().set_value(value)
            self._scroll_to(self.listbox.get_selected_row())
            return False

        def app_name(self, app_id):
            return app_name(app_id)

        def _is_shown(self, row):
            clip = row.clip
            if self.kind == PINNED:
                if not clip.pinned:
                    return False
            elif self.kind is not None and (clip.secret or clip.kind != self.kind):
                return False
            query = self.search.get_text().strip()
            return not query or clips.matches(clip, query, row.app_name)

        def _first(self):
            """The last thing copied, else the first pinned one."""
            shown = self._shown_rows()
            return next(
                (row for row in shown if not row.clip.pinned), shown[0] if shown else None
            )

        def _shown_rows(self):
            return [row for row in self.rows.values() if self._is_shown(row)]

        def _set_header(self, row, before):
            group = clips.group_of(row.clip)
            if before is not None and clips.group_of(before.clip) == group:
                row.set_header(None)
                return
            header = Gtk.Label(label=group, xalign=0)
            header.add_css_class("clipboard-dialog-group")
            row.set_header(header)

        def _update_badges(self):
            """The numbers that paste, or the order of the marked ones."""
            quick = 0
            for row in self._shown_rows():
                # 1 is always the last thing copied, however many are pinned.
                counts = self.kind == PINNED or not row.clip.pinned
                quick += counts
                row.key = quick if counts and quick <= QUICK_KEYS else None
                if self.marked or self.marking:
                    marked = row.clip.id in self.marked
                    place = self.marked.index(row.clip.id) + 1 if marked else None
                    row.set_badge(str(place) if marked else None, marked)
                else:
                    typing = bool(self.search.get_text())
                    row.set_badge(
                        str(row.key) if row.key and not typing else None
                    )

        def _on_search_changed(self, _entry):
            self._refilter()

        def _set_kind(self, kind):
            self.kind = kind
            self._update_filters()
            self._refilter()

        def _update_filters(self):
            for kind, button in self.filters.items():
                (
                    button.add_css_class
                    if kind == self.kind
                    else button.remove_css_class
                )("on")

        def _refilter(self):
            self.listbox.invalidate_filter()
            self.listbox.invalidate_headers()
            if self.listbox.get_selected_row() not in self._shown_rows():
                self.listbox.select_row(self._first())
            self._update_badges()
            self._show_selected()
            self._scroll_to(self.listbox.get_selected_row())

        def _scroll_to(self, row):
            if row is None:
                return
            found, bounds = row.compute_bounds(self.listbox)
            if found:
                self.list_scroller.get_vadjustment().clamp_page(
                    bounds.get_y(), bounds.get_y() + bounds.get_height()
                )

        def _move(self, step):
            shown = self._shown_rows()
            if not shown:
                return
            row = self.listbox.get_selected_row()
            place = shown.index(row) + step if row in shown else 0
            row = shown[max(0, min(len(shown) - 1, place))]
            self.listbox.select_row(row)
            self._scroll_to(row)

        def _on_row_selected(self, _listbox, row):
            new = row.clip.id if row is not None else None
            if new != self.selected_id:
                self.selected_id = new
                self._show_selected()

        def _show_selected(self):
            if self.dialog is None:
                return
            by_id = {clip.id: clip for clip in self.clips}
            row = self.listbox.get_selected_row()
            self.selected_id = row.clip.id if row is not None else None
            self.detail.set_clip(
                row.clip if row is not None else None, [by_id[i] for i in self.marked]
            )

        def empty_text(self):
            if self.search.get_text() or self.kind is not None:
                return tr("Nothing like that")
            if self.server.private:
                return tr("Private is on: nothing is saved")
            return tr("What you copy shows up here")

        # Marking several

        def _set_marking(self, on):
            self.marking = on
            if not on:
                self.marked = []
            (
                self.mark_button.add_css_class
                if on
                else self.mark_button.remove_css_class
            )("on")
            self._update_badges()
            self._show_selected()

        def _mark(self, row):
            """Marks an entry or takes the mark away."""
            if row is None or row.clip.secret:
                return
            if row.clip.id in self.marked:
                self.marked.remove(row.clip.id)
            else:
                self.marked.append(row.clip.id)
            self._update_badges()
            self._show_selected()

        def _on_row_pressed(self, gesture, presses, _x, _y, row):
            button = gesture.get_current_button()
            state = gesture.get_current_event_state()
            if button == Gdk.BUTTON_SECONDARY:
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                self._open_menu(row)
            elif button == Gdk.BUTTON_PRIMARY and (
                self.marking or state & Gdk.ModifierType.CONTROL_MASK
            ):
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                if presses == 1:
                    self._mark(row)

        # Keys

        def _on_key_pressed(self, _controller, key, _code, state):
            control = state & Gdk.ModifierType.CONTROL_MASK
            shift = state & Gdk.ModifierType.SHIFT_MASK
            enter = key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
            if self.detail.editing:
                # Esc ends the change, Ctrl+Enter pastes it
                if key == Gdk.KEY_Escape:
                    self._end_edit()
                elif enter and control:
                    self.paste_shown()
                else:
                    return False
                return True
            if key == Gdk.KEY_Escape:
                if self.search.get_text():
                    self.search.set_text("")
                elif self.marked or self.marking:
                    self._set_marking(False)
                else:
                    self.close_dialog()
                return True
            if key in (Gdk.KEY_Down, Gdk.KEY_Up):
                self._move(1 if key == Gdk.KEY_Down else -1)
                return True
            if isinstance(self.dialog.get_focus(), Gtk.Button) and enter:
                return False
            if enter:
                (self.copy_shown if shift else self.paste_shown)()
                return True
            if key == Gdk.KEY_space and control:
                self._mark(self.listbox.get_selected_row())
                return True
            return self._quick_paste(key, state)

        def _quick_paste(self, key, state):
            """1 to 9 paste an entry. In a search they are part of it."""
            held = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
            number = Gdk.keyval_to_unicode(key) - ord("0")
            if (
                not 1 <= number <= QUICK_KEYS
                or state & held
                or self.search.get_text()
                or self.marked
                or self.marking
            ):
                return False
            row = next((r for r in self._shown_rows() if r.key == number), None)
            if row is not None:
                self._paste([row.clip])
            return True

        def _end_edit(self):
            self.dialog.set_focus(None)
            self._show_selected()
            if self._load_again:
                self.reload()

        # What the detail's buttons do

        def _shown(self):
            row = self.listbox.get_selected_row()
            return row.clip if row is not None else None

        def _acted_on(self):
            """The marked entries, else the shown one."""
            by_id = {clip.id: clip for clip in self.clips}
            clip = self._shown()
            return [by_id[i] for i in self.marked] or ([clip] if clip else [])

        def _content(self):
            """What Enter pastes: a list of one entry or text."""
            if self.marked:
                text = clips.joined(self._acted_on())
                return [text] if text else []
            text = self.detail.current_text()
            clip = self._shown()
            if text is not None:
                return [text] if text else []
            return [clip] if clip else []

        def paste_shown(self):
            content = self._content()
            if content:
                self._paste(content)

        def paste_each(self, tab):
            self._paste(self._acted_on(), tab)

        def copy_shown(self):
            content = self._content()
            if content:
                self._put(content[0])
                self.close_dialog()

        def copy_text(self, text):
            self._put(text)
            self.close_dialog()

        def toggle_pin(self):
            chosen = self._acted_on()
            pin = not all(clip.pinned for clip in chosen)

            async def change():
                for clip in chosen:
                    if clip.id > 0:
                        await self.server.update_pin_status(clip.id, pin)

            self._then_reload(change())

        def delete_shown(self):
            chosen = self._acted_on()

            async def change():
                for clip in chosen:
                    await self.server.delete_item(clip.id)

            self._then_reload(change())

        def keep(self, clip):
            def kept(new_id):
                self.selected_id = new_id
                self.reload()

            self.run_in_async_task(self.server.keep_secret(clip.id), kept)

        def open(self, clip):
            address = (
                clip.content.strip()
                if clip.kind == clips.LINK
                else Gio.File.new_for_path(clip.paths[0]).get_uri()
            )
            self._launch(address)

        def open_folder(self, clip):
            folder = os.path.dirname(clip.paths[0].rstrip("/")) or "/"
            self._launch(Gio.File.new_for_path(folder).get_uri())

        def can_note(self):
            """Is the notes plugin there to take an entry?"""
            return hasattr(self.plugins.get("notes"), "add_copied")

        def save_as_note(self, clip):
            self.plugins["notes"].add_copied(clip.content, clip.paths, clip.kind)
            self.close_dialog()

        def _launch(self, address):
            try:
                Gio.AppInfo.launch_default_for_uri(address, None)
            except GLib.Error as e:
                self.notify_send(
                    tr("Clipboard"),
                    tr("Could not open it: {message}", message=e.message),
                )
            self.close_dialog()

        def _open_menu(self, row):
            """Right click: pin, name, delete."""
            self.listbox.select_row(row)
            clip = row.clip
            menu = Gtk.Popover()
            menu.set_parent(row)
            menu.connect("closed", lambda p: GLib.idle_add(p.unparent))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.add_css_class("clipboard-dialog-menu")

            def do(coroutine):
                menu.popdown()
                self._then_reload(coroutine)

            if clip.expires is None:
                box.append(
                    make_button(
                        tr("Unpin") if clip.pinned else tr("Pin"),
                        lambda: do(
                            self.server.update_pin_status(clip.id, not clip.pinned)
                        ),
                        "pin",
                    )
                )
                name = Gtk.Entry(
                    text=clip.label or "", placeholder_text=tr("Give it a name")
                )
                name.connect(
                    "activate",
                    lambda e: do(
                        self.server.update_label(clip.id, e.get_text().strip() or None)
                    ),
                )
                box.append(name)
            box.append(
                make_button(
                    tr("Delete"), lambda: do(self.server.delete_item(clip.id)), "trash"
                )
            )
            menu.set_child(box)
            menu.popup()

        # Copying and pasting

        def _find_target(self):
            """The window to paste into: the one with the keyboard, or the one
            that had it before the panel was clicked."""
            window = self.ipc.get_focused_window()
            if window:
                return window
            last = self._last_window
            window = self.ipc.get_window(last["id"]) if last and last.get("id") else None
            if window and (
                window.get("sticky")
                or window.get("workspace") == self.ipc.get_active_workspace_number()
            ):
                return window
            return None

        @property
        def more_terminals(self):
            return self.setting(["client", "terminals"])

        def can_paste(self):
            return bool(
                self.target and self.setting(["client", "paste_directly"])
            )

        def can_paste_each(self):
            return self.can_paste() and shutil.which("wl-copy") is not None

        def paste_words(self, how=""):
            """The words on the blue button."""
            if not self.can_paste():
                return tr("Copy {how}", how=how).strip()
            app = self.app_name(self.target.get("app_id") or "")
            return " ".join(
                p for p in (tr("Paste"), how, tr("into {app}", app=app)) if p
            )

        def _put(self, content, unfocused=False):
            """Makes an entry or a text what the clipboard holds.

            Args:
                unfocused: The window is closed. An app without the keyboard
                    may not set the clipboard, wl-copy may.
            """
            clipboard = Gdk.Display.get_default().get_clipboard()
            if isinstance(content, str):
                text, files = content, []
                if self.marked:
                    # Joined entries, which are in the history already
                    self.server.mark_self_copy(content)
            else:
                # The server would capture this copy as a new history item.
                self.server.mark_self_copy(content.content)
                if content.image:
                    self._put_image(clipboard, content.image)
                    return
                files = [Gio.File.new_for_path(path) for path in content.paths]
                text = "\n".join(content.paths) if files else content.content
            if unfocused:
                self._wl_copy("text/plain;charset=utf-8", text.encode())
                return
            provider = Gdk.ContentProvider.new_for_value(text)
            if files:
                # File managers take the files, everything else the text.
                provider = Gdk.ContentProvider.new_union(
                    [
                        Gdk.ContentProvider.new_for_value(
                            Gdk.FileList.new_from_list(files)
                        ),
                        provider,
                    ]
                )
            clipboard.set_content(provider)

        def copy_unfocused(self, clip):
            """Copies an entry while an app has the keyboard. False when it can't."""
            if shutil.which("wl-copy") is None:
                return False
            self._put(clip, unfocused=True)
            return True

        def _wl_copy(self, kind, data):
            """False when wl-copy is missing or fails."""
            if not shutil.which("wl-copy"):
                return False
            try:
                subprocess.run(
                    ["wl-copy", "--type", kind],
                    input=data,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=True,
                )
            except (OSError, subprocess.SubprocessError) as e:
                self.logger.error(f"Clipboard: wl-copy failed: {e}")
                return False
            return True

        def _put_image(self, clipboard, path):
            """As image/png only: apps that prefer text would paste the path."""
            try:
                texture = Gdk.Texture.new_from_filename(path)
                if mimetypes.guess_type(path)[0] == "image/png":
                    with open(path, "rb") as file:
                        data = file.read()
                else:
                    data = texture.save_to_png_bytes().get_data()
            except (GLib.Error, OSError) as e:
                self.logger.error(f"Clipboard: image copy failed: {e}")
                return
            if not self._wl_copy("image/png", data):
                clipboard.set_texture(texture)

        def _paste(self, contents, tab=False):
            """Copies, closes the window, and presses the paste keys in the app."""
            if not contents:
                return
            target, can = self.target, self.can_paste()
            self._put(contents[0])
            self.close_dialog()
            if can:
                self._when_focused(target, lambda: self._press(target, contents, tab))

        def _when_focused(self, target, then):
            looks = 0

            def look():
                nonlocal looks
                looks += 1
                window = self.ipc.get_focused_window()
                if window and window.get("id") == target["id"]:
                    then()
                    return False
                if looks == ASK_AFTER:
                    self.ipc.set_focus(target["id"])
                if looks >= GIVE_UP_AFTER:
                    self.notify_send(
                        tr("Clipboard"), tr("Copied. The app was not ready to paste.")
                    )
                    return False
                return True

            GLib.timeout_add(LOOK_MS, look)

        def _press(self, target, contents, tab):
            app = target.get("app_id") or ""
            self.ipc.type_key(clips.paste_key(app, self.more_terminals))
            rest = contents[1:]
            if not rest:
                return
            first = contents[0]
            image = not isinstance(first, str) and bool(first.image)

            def next_one():
                window = self.ipc.get_focused_window()
                if not window or window.get("id") != target["id"]:
                    # The user went somewhere else.
                    return False
                if tab:
                    self.ipc.type_key("Tab")
                self._put(rest[0], unfocused=True)
                GLib.timeout_add(
                    LOOK_MS * 2, lambda: (self._press(target, rest, tab), False)[1]
                )
                return False

            GLib.timeout_add(NEXT_IMAGE_MS if image else NEXT_TEXT_MS, next_one)

    return ClipboardClient
