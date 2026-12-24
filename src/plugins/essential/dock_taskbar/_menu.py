"""Context menus of the dock taskbar.

Right click on an icon opens the menu of its application, on an icon of a capsule that
of the window plus a row for the whole container, on a thumbnail that of the window.
They share their rows: what to do with the window, where it goes, its sound, its own
menus (File, Edit...) when it has any, and last what closes it.

"Move to container", "Send to output", the notes and the app's own menus swap the
content of the popover for a page with a Back row. Icons are reordered by dragging them
(see DockTaskbarUI), not from the menu.
"""


from src.shared.i18n import tr

from ._audio import DockTaskbarAudio
from ._model import BOX, container_choices

NEW_OUTPUT_SIZE = (1920, 1080)
# Rows of a page before it scrolls, and names in the row of the app's own menus.
PAGE_HEIGHT = 420
TOP_MENUS_NAMED = 3
LISTED_NOTES = 8


class DockTaskbarMenu:
    """Builds and shows the popover menus."""

    def __init__(self, plugin_instance):
        """Initializes the menu handler.

        Args:
            plugin_instance: The DockTaskbarPlugin instance.
        """
        self.plugin = plugin_instance
        self.popover = None
        self._closed_id = 0
        self._main = None
        # The menus of the app itself, while they can be used.
        self._app_menu = None
        self.audio = DockTaskbarAudio()

    # --- building blocks ---

    def _row(self, label_text, icon_name, callback, keep_open=False, end=""):
        """A menu button with an icon and a label.

        The menu closes on click unless ``keep_open``: rows that open a page, which
        have an arrow. ``end`` is a word at the right of the row.
        """
        from gi.repository import Gtk, Pango

        btn = Gtk.Button()
        btn.set_has_frame(False)
        btn.add_css_class("dock-menu-item")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=11)
        box.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image()
        self.plugin.ui._set_icon(icon, icon_name, 17)
        label = Gtk.Label(label=label_text)
        label.set_xalign(0)
        label.set_hexpand(True)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(34)
        box.append(icon)
        box.append(label)
        if end:
            words = Gtk.Label(label=end)
            words.add_css_class("dock-menu-end")
            box.append(words)
        if keep_open:
            arrow = Gtk.Image(icon_name="tabler-chevron-right-symbolic", pixel_size=15)
            arrow.add_css_class("dock-menu-end")
            box.append(arrow)
        btn.set_child(box)

        def clicked(_):
            if not keep_open:
                self.popdown()
            callback()

        btn.connect("clicked", clicked)
        return btn

    @staticmethod
    def _column(sections):
        """The rows of ``sections`` (lists of rows), with a line between two of them."""
        from gi.repository import Gtk

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        for rows in filter(None, sections):
            if box.get_first_child() is not None:
                line = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                line.add_css_class("dock-menu-line")
                box.append(line)
            for row in rows:
                box.append(row)
        return box

    @staticmethod
    def _heading(text):
        from gi.repository import Gtk

        label = Gtk.Label(label=text, xalign=0)
        label.add_css_class("dock-menu-heading")
        return label

    def _open(self, parent, sections, x, y):
        """Shows a popover with the ``sections`` pointing at (x, y) of ``parent``."""
        from gi.repository import Gdk, Gtk

        self._unparent()
        popover = Gtk.Popover()
        popover.set_parent(parent)
        popover.set_has_arrow(False)
        popover.set_autohide(True)
        popover.add_css_class("dock-context-menu")
        box = self._column(sections)
        popover.set_child(box)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        # The thumbnails stay while one of their cards has a menu open.
        self._closed_id = popover.connect(
            "closed", lambda *_: self.plugin.preview.release()
        )
        self.popover = popover
        self._main = box
        popover.popup()

    def _show_page(self, sections, back):
        """Swaps the content of the open menu for a page; ``back`` leaves it."""
        from gi.repository import Gtk

        if self.popover is None:
            return
        first = self._row(
            tr("Back"), "tabler-chevron-left-symbolic", back, keep_open=True
        )
        # It leads back, not on.
        first.get_child().remove(first.get_child().get_last_child())
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_propagate_natural_width(True)
        scroll.set_max_content_height(PAGE_HEIGHT)
        scroll.set_child(self._column([[first], *sections]))
        self.popover.set_child(scroll)

    def _show_main(self):
        if self.popover is not None and self._main is not None:
            self.popover.set_child(self._main)

    def _unparent(self):
        if self.popover is not None:
            # Replacing a menu must not release the thumbnails the new one holds.
            if self._closed_id:
                self.popover.disconnect(self._closed_id)
                self._closed_id = 0
            self.popover.popdown()
            self.popover.unparent()
            self.popover = None
            self._main = None
        if self._app_menu is not None:
            self._app_menu.close()
            self._app_menu = None

    def destroy(self):
        """Plugin shutdown."""
        self._unparent()
        self.audio.close()

    def is_open(self):
        """Whether a context menu is on screen."""
        return bool(self.popover and self.popover.get_visible())

    def popdown(self):
        """Hides the menu."""
        if self.popover is not None:
            self.popover.popdown()

    def forget(self, widget):
        """A widget is being removed: drop the menu if it hangs on it."""
        if self.popover is not None and self.popover.get_parent() is widget:
            self._unparent()

    # --- the menus ---

    def show_app(self, button, x, y, entry):
        """Menu of an icon: launching, window state, audio, closing, pinning.

        With several windows, what is for one of them is for the one used last.
        """
        if entry is None:
            return
        if entry.kind == BOX:
            self.show_box(button, x, y, entry)
            return
        p = self.plugin
        views = entry.views or entry.contained
        view = p._last_focused_view(entry, views) if views else None
        states = self._view_states(views)
        close = []
        if views:
            text = tr("Close all windows") if len(views) > 1 else tr("Close window")
            close.append(
                self._row(
                    text,
                    "tabler-x-symbolic",
                    lambda: [p.close_view(v) for v in views],
                )
            )
        app_menu, app_line = self._app_menu_place()
        self._open(
            button,
            [
                self._new_rows(entry) + self._window_rows(entry, view),
                self._flag_rows(states) if states else [],
                self._place_rows(view, states),
                self._audio_rows(states),
                app_menu,
                self._pin_rows(entry),
                close,
            ],
            x,
            y,
        )
        self._find_app_menu(view, app_line)

    def show_box(self, capsule, x, y, entry, view_id=None):
        """Menu of a capsule, for the window under the pointer when there is one."""
        if entry is None:
            return
        p = self.plugin
        tab = next((t for t in entry.tabs if t.views[0].get("id") == view_id), None)
        close_all = self._row(
            tr("Close all {count} windows", count=len(entry.views)),
            "tabler-stack-2-symbolic",
            lambda: p.close_all(entry),
        )
        if tab is None:
            states = [(v.get("id"), v) for v in entry.views]
            self._open(capsule, [self._audio_rows(states), [close_all]], x, y)
            return
        view = tab.views[0]
        states = self._view_states([view])
        app_menu, app_line = self._app_menu_place()
        close = self._row(
            tr("Close window"), "tabler-x-symbolic", lambda: p.close_view(view)
        )
        self._open(
            capsule,
            [
                self._new_rows(tab) + self._window_rows(tab, view),
                self._flag_rows(states, sticky=False) if states else [],
                self._place_rows(view, states),
                self._audio_rows(states),
                app_menu,
                # The place of a launcher is changed on its own icon.
                [] if tab.pinned else self._pin_rows(tab),
                [close, close_all],
            ],
            x,
            y,
        )
        self._find_app_menu(view, app_line)

    def show_window(self, widget, x, y, view):
        """Menu of one window (opened from its thumbnail card)."""
        p = self.plugin
        vid = view.get("id")
        state = p.ipc.get_window(vid) if vid is not None else None
        if not state:
            return
        fullscreen = state.get("fullscreen", False)
        ipc = p.ipc
        states = [(vid, state)]
        rows = [
            self._row(
                tr("Restore") if fullscreen else tr("Fullscreen"),
                "tabler-maximize-symbolic",
                lambda: ipc.set_window_fullscreen(vid, not fullscreen),
            ),
            self._capture_row(view),
        ]
        next_output = self._row(
            tr("Move to next output"),
            "tabler-chevron-right-symbolic",
            lambda: ipc.move_window_to_monitor(vid, "next"),
        )
        close = self._row(
            tr("Close window"), "tabler-x-symbolic", lambda: p.close_view(view)
        )
        self._open(
            widget,
            [
                rows,
                self._flag_rows(states),
                [next_output, *self._place_rows(view, states)],
                self._audio_rows(states),
                [close],
            ],
            x,
            y,
        )
        p.preview.hold()

    # --- rows shared by the menus ---

    def _view_states(self, views):
        """(window id, IPC state) of every window of ``views`` that still exists."""
        states = []
        for view in views:
            vid = view.get("id")
            state = self.plugin.ipc.get_window(vid) if vid is not None else None
            if state:
                states.append((vid, state))
        return states

    def _new_rows(self, entry):
        p = self.plugin
        if not p.command_for(entry):
            return []
        return [
            self._row(tr("New window"), "tabler-plus-symbolic", lambda: p.launch(entry))
        ]

    def _pin_rows(self, entry):
        p = self.plugin
        if not entry.pinned:
            if not p.command_for(entry):
                return []
            return [
                self._row(
                    tr("Pin to dock"),
                    "tabler-layout-bottombar-symbolic",
                    lambda: p.pin(entry),
                )
            ]
        hidden = entry.hidden
        return [
            self._row(
                tr("Show in dock") if hidden else tr("Hide in revealer"),
                f"tabler-eye{'' if hidden else '-off'}-symbolic",
                lambda: p.set_hidden(entry, not hidden),
            ),
            self._row(
                tr("Unpin from dock"), "tabler-minus-symbolic", lambda: p.unpin(entry)
            ),
        ]

    def _capture_row(self, view):
        return self._row(
            tr("Capture this window"),
            "tabler-camera-symbolic",
            lambda: self.plugin.capture(view),
        )

    def _window_rows(self, entry, view):
        """The picture and the notes of a running app."""
        if view is None:
            return []
        return [self._capture_row(view), *self._note_rows(entry, view)]

    def _note_rows(self, entry, view):
        p = self.plugin
        notes = p.plugins.get("notes")
        app = view.get("app_id") or ""
        if not app or not hasattr(notes, "notes_for"):
            return []
        name = p.name_for(entry)
        found = notes.notes_for(app)
        if not found:
            return [
                self._row(
                    tr("New note for {name}", name=name),
                    "tabler-note-symbolic",
                    lambda: notes.new_note_for(app),
                )
            ]

        def show():
            rows = [
                self._row(
                    notes.note_title(note),
                    "tabler-note-symbolic",
                    lambda note=note: notes.open_note(note.id),
                )
                for note in found[:LISTED_NOTES]
            ]
            new = self._row(
                tr("New note"), "tabler-plus-symbolic", lambda: notes.new_note_for(app)
            )
            self._show_page([rows, [new]], self._show_main)

        return [
            self._row(
                tr("Notes for {name}", name=name),
                "tabler-note-symbolic",
                show,
                keep_open=True,
                end=str(len(found)),
            )
        ]

    def _flag_rows(self, states, sticky=True):
        """Always on top and sticky for a group of windows.

        A row turns its flag off only when every window has it on, otherwise it
        turns the flag on for all of them. ``sticky`` False leaves that row out: a
        window of a container is on one workspace.
        """
        ipc = self.plugin.ipc
        ids = [vid for vid, _ in states]

        def flag(words, off_words, icon, key, setter):
            on = all(state.get(key, False) for _, state in states)
            return self._row(
                off_words if on else words,
                icon,
                lambda: [setter(vid, not on) for vid in ids],
            )

        rows = [
            flag(
                tr("Always on top"),
                tr("Not always on top"),
                "tabler-pin-symbolic",
                "always-on-top",
                ipc.set_window_always_on_top,
            )
        ]
        if sticky:
            rows.append(
                flag(
                    tr("Sticky"),
                    tr("Unstick"),
                    "tabler-layout-grid-symbolic",
                    "sticky",
                    ipc.set_window_sticky,
                )
            )
        return rows

    def _place_rows(self, view, states):
        """Where the window goes, and stopping its app."""
        if view is None or not states:
            return []
        p = self.plugin
        frozen = any(state.get("frozen", False) for _, state in states)
        return [
            self._row(
                tr("Move to container"),
                "tabler-layout-columns-symbolic",
                lambda: self._show_containers(view),
                keep_open=True,
            ),
            *self._send_rows(states),
            self._row(
                tr("Unfreeze app") if frozen else tr("Freeze app"),
                "tabler-snowflake-symbolic",
                lambda: p.told(p.ipc.toggle_freeze(view["id"])),
            ),
        ]

    # --- containers ---

    def _show_containers(self, view):
        """The containers there are, and the windows to start one with."""
        p = self.plugin
        ipc, vid = p.ipc, view["id"]
        windows = [v for v in ipc.list_windows() or [] if p.is_valid_view(v)]
        now = next((v for v in windows if v["id"] == vid), view)
        containers, loose = container_choices(windows, now)

        def app(window):
            return p.window_name(window)

        there = [
            self._row(
                name or ", ".join(dict.fromkeys(app(v) for v in members)),
                "tabler-layout-columns-symbolic",
                lambda cid=cid: p.told(ipc.move_to_container(cid, vid)),
                end=str(len(members)),
            )
            for cid, name, members in containers
        ]
        new = [
            self._row(
                v.get("title") or app(v),
                p.window_icon(v),
                lambda other=v["id"]: p.told(ipc.container_with(other, vid)),
            )
            for v in loose
        ]
        leave = []
        if now.get("container"):
            leave.append(
                self._row(
                    tr("Take out of its container"),
                    "tabler-external-link-symbolic",
                    lambda: p.told(ipc.leave_container(vid)),
                )
            )
        if there:
            there.insert(0, self._heading(tr("Move to")))
        if new:
            new.insert(0, self._heading(tr("New container with")))
        if not (there or new or leave):
            there = [self._heading(tr("There is no other window to share one with"))]
        self._show_page([leave, there, new], self._show_main)

    # --- outputs ---

    def _send_rows(self, states):
        """"Send to output" for a group of windows; it opens the outputs page."""
        ids = [vid for vid, _ in states]
        here = {state.get("output") for _, state in states}
        return [
            self._row(
                tr("Send to output"),
                "tabler-device-desktop-symbolic",
                lambda: self._show_outputs(ids, here),
                keep_open=True,
            )
        ]

    def _show_outputs(self, ids, here):
        """The outputs a window can be sent to.

        ``here`` holds the outputs the windows are on; when all of them are on
        one output, that output is not offered.
        """
        try:
            outputs = self.plugin.ipc.list_outputs() or []
        except Exception:
            outputs = []
        names = [o.get("name") for o in outputs if o.get("name")]
        if len(here) == 1:
            names = [n for n in names if n not in here]
        rows = [
            self._row(
                name, "tabler-device-desktop-symbolic", lambda name=name: self._send(ids, name)
            )
            for name in names
        ]
        new = self._row(
            tr("New output"), "tabler-plus-symbolic", lambda: self._send_to_new(ids)
        )
        self._show_page([rows, [new]], self._show_main)

    def _send(self, ids, target):
        """Moves the windows ``ids`` to the output named ``target``."""
        ipc = self.plugin.ipc
        for vid in ids:
            ipc.move_window_to_monitor(vid, target)

    def _send_to_new(self, ids):
        """Creates a transient output and sends the windows there."""
        name = self.plugin.ipc.create_output(*NEW_OUTPUT_SIZE)
        if name:
            self._send(ids, name)

    # --- sound ---

    def _audio_rows(self, states):
        """Mute / Unmute rows, only for windows whose app has playback streams."""
        pids = [state.get("pid") for _, state in states]
        audio = self.audio
        muted, unmuted = audio.state(pids)
        rows = []
        if unmuted:
            rows.append(
                self._row(
                    tr("Mute audio"),
                    "tabler-volume-off-symbolic",
                    lambda: audio.set_mute(pids, True),
                )
            )
        if muted:
            rows.append(
                self._row(
                    tr("Unmute audio"),
                    "tabler-volume-symbolic",
                    lambda: audio.set_mute(pids, False),
                )
            )
        return rows

    # --- the menus of the app itself ---

    @staticmethod
    def _app_menu_place():
        """The section for the app's own menus: hidden until they are read."""
        from gi.repository import Gtk

        place = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        place.set_visible(False)
        return [place], place

    def _find_app_menu(self, view, place):
        """Asks for the menus of a window. Most apps have none to give."""
        line = place.get_prev_sibling()
        if line is not None:
            line.set_visible(False)
        reader = self.plugin.plugins.get("global_menu")
        if view is None or not hasattr(reader, "read_menu"):
            return
        popover = self.popover

        def show(menu):
            if self.popover is not popover or not self.is_open():
                menu.close()
                return
            self._app_menu = menu
            top = menu.top
            names = ", ".join(entry.label for entry in top[:TOP_MENUS_NAMED])
            place.append(
                self._row(
                    names,
                    "tabler-menu-2-symbolic",
                    lambda: self._show_app_menu(top, self._show_main),
                    keep_open=True,
                )
            )
            place.set_visible(True)
            if line is not None:
                line.set_visible(True)

        reader.read_menu(view.get("id"), show)

    def _show_app_menu(self, entries, back):
        """A page with ``entries`` of the app's own menu."""
        from src.plugins.experimental.global_menu._menu_model import (
            entry_label,
            split_sections,
        )

        menu = self._app_menu

        def open_entry(entry):
            def show(children):
                if self._app_menu is not menu or menu is None:
                    return
                if children:
                    self._show_app_menu(
                        children, lambda: self._show_app_menu(entries, back)
                    )
                else:
                    # Nothing below it: it is the action itself.
                    menu.click(entry.id)
                    self.popdown()

            menu.children(entry, show)

        sections = []
        for section in split_sections(entries):
            rows = []
            for entry in section:
                if not entry.label:
                    continue
                below = entry.has_submenu or entries is menu.top
                row = self._row(
                    entry_label(entry),
                    "",
                    (lambda e=entry: open_entry(e))
                    if below
                    else (lambda e=entry: menu.click(e.id)),
                    keep_open=below,
                )
                row.get_child().get_first_child().set_visible(False)
                row.set_sensitive(entry.enabled)
                rows.append(row)
            sections.append(rows)
        self._show_page(sections, back)
