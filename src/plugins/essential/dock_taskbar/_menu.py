"""Context menus of the dock taskbar.

Right click on an icon opens the application menu (new window, always on top,
sticky, send to output, mute/unmute, close all, pin/unpin). Icons are reordered by dragging
them (see DockTaskbarUI), not from the menu. Right click on a thumbnail
card opens the menu of that one window (fullscreen, always on top, sticky,
next output, send to output, mute/unmute, close).

"Send to Output" swaps the menu for a list of the outputs jff drives plus
"New Output", which creates a transient output and sends the windows there.
"""

NEW_OUTPUT_SIZE = (1920, 1080)

from ._audio import DockTaskbarAudio
from ._model import BOX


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
        self.audio = DockTaskbarAudio()

    # --- building blocks ---

    def _row(self, label_text, icon_name, callback, keep_open=False):
        """A menu button with an icon and a label.

        The menu closes on click unless ``keep_open`` (rows that open a submenu).
        """
        from gi.repository import Gtk

        btn = Gtk.Button()
        btn.set_has_frame(False)
        btn.add_css_class("dock-menu-item")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(18)
        label = Gtk.Label(label=label_text)
        label.set_xalign(0)
        box.append(icon)
        box.append(label)
        btn.set_child(box)

        def clicked(_):
            if not keep_open:
                self.popdown()
            callback()

        btn.connect("clicked", clicked)
        return btn

    def _open(self, parent, rows, x, y):
        """Shows a popover with ``rows`` pointing at (x, y) of ``parent``."""
        from gi.repository import Gdk, Gtk

        self._unparent()
        popover = Gtk.Popover()
        popover.set_parent(parent)
        popover.set_has_arrow(False)
        popover.set_autohide(True)
        popover.add_css_class("dock-context-menu")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for row in rows:
            box.append(row)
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

    # --- application menu ---

    def show_app(self, button, x, y, entry):
        """Menu of an icon: launching, window state, audio, closing, pinning."""
        if entry is None:
            return
        if entry.kind == BOX:
            self.show_box(button, x, y, entry)
            return
        p = self.plugin
        rows = []
        if p.command_for(entry):
            rows.append(self._row("New Window", "window-new-symbolic", lambda: p.launch(entry)))
        if entry.running:
            states = self._view_states(entry.views)
            if states:
                rows.extend(self._flag_rows(states))
                rows.extend(self._send_rows(states))
                rows.extend(self._audio_rows(states))
            label = "Close All Windows" if len(entry.views) > 1 else "Close Window"
            rows.append(self._row(label, "window-close-symbolic", lambda: p.close_all(entry)))
        if entry.pinned:
            if entry.hidden:
                rows.append(self._row("Show in Dock", "view-reveal-symbolic", lambda: p.set_hidden(entry, False)))
            else:
                rows.append(self._row("Hide in Revealer", "view-conceal-symbolic", lambda: p.set_hidden(entry, True)))
            rows.append(self._row("Unpin from Dock", "list-remove-symbolic", lambda: p.unpin(entry)))
        elif p.command_for(entry):
            rows.append(self._row("Pin to Dock", "pin-symbolic", lambda: p.pin(entry)))
        if rows:
            self._open(button, rows, x, y)

    # --- container menu ---

    def show_box(self, capsule, x, y, entry, view_id=None):
        """Menu of a capsule, with rows for the window under the pointer first."""
        if entry is None:
            return
        p = self.plugin
        rows = []
        tab = next((t for t in entry.tabs if t.views[0].get("id") == view_id), None)
        if tab is not None:
            view = tab.views[0]
            if p.command_for(tab):
                rows.append(self._row("New Window", "window-new-symbolic", lambda: p.launch(tab)))
                if not tab.pinned:
                    rows.append(self._row("Pin to Dock", "pin-symbolic", lambda: p.pin(tab)))
            rows.extend(self._audio_rows([(view_id, view)]))
            rows.append(self._row("Close Window", "window-close-symbolic", lambda: p.close_view(view)))
        else:
            rows.extend(self._audio_rows([(v.get("id"), v) for v in entry.views]))
        rows.append(
            self._row(
                f"Close All {len(entry.views)} Windows",
                "window-close-symbolic",
                lambda: p.close_all(entry),
            )
        )
        self._open(capsule, rows, x, y)

    # --- window menu ---

    def show_window(self, widget, x, y, view):
        """Menu of one window (opened from its thumbnail card)."""
        p = self.plugin
        vid = view.get("id")
        state = p.ipc.get_window(vid) if vid is not None else None
        if not state:
            return
        fullscreen = state.get("fullscreen", False)
        atop = state.get("always-on-top", False)
        sticky = state.get("sticky", False)
        ipc = p.ipc
        rows = [
            self._row(
                "Restore" if fullscreen else "Fullscreen",
                "view-fullscreen-symbolic",
                lambda: ipc.set_window_fullscreen(vid, not fullscreen),
            ),
            self._row(
                "Lower" if atop else "Always on Top",
                "go-top-symbolic",
                lambda: ipc.set_window_always_on_top(vid, not atop),
            ),
            self._row(
                "Unstick" if sticky else "Sticky",
                "pin-symbolic",
                lambda: ipc.set_window_sticky(vid, not sticky),
            ),
            self._row(
                "Move to Next Output",
                "go-next-symbolic",
                lambda: ipc.move_window_to_monitor(vid, "next"),
            ),
            *self._send_rows([(vid, state)]),
            *self._audio_rows([(vid, state)]),
            self._row("Close Window", "window-close-symbolic", lambda: p.close_view(view)),
        ]
        self._open(widget, rows, x, y)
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

    def _flag_rows(self, states):
        """Always on top and sticky for a group of windows.

        A row turns its flag off only when every window has it on, otherwise it
        turns the flag on for all of them.
        """
        ipc = self.plugin.ipc
        ids = [vid for vid, _ in states]
        atop = all(state.get("always-on-top", False) for _, state in states)
        sticky = all(state.get("sticky", False) for _, state in states)

        def apply(setter, on):
            for vid in ids:
                setter(vid, on)

        return [
            self._row(
                "Lower" if atop else "Always on Top",
                "go-top-symbolic",
                lambda: apply(ipc.set_window_always_on_top, not atop),
            ),
            self._row(
                "Unstick" if sticky else "Sticky",
                "pin-symbolic",
                lambda: apply(ipc.set_window_sticky, not sticky),
            ),
        ]

    def _send_rows(self, states):
        """"Send to Output" for a group of windows; it opens the outputs submenu."""
        ids = [vid for vid, _ in states]
        here = {state.get("output") for _, state in states}
        return [
            self._row(
                "Send to Output",
                "video-display-symbolic",
                lambda: self._show_outputs(ids, here),
                keep_open=True,
            )
        ]

    def _show_outputs(self, ids, here):
        """Swaps the open menu for the outputs a window can be sent to.

        ``here`` holds the outputs the windows are on; when all of them are on
        one output, that output is not offered.
        """
        from gi.repository import Gtk

        if self.popover is None:
            return
        try:
            outputs = self.plugin.ipc.list_outputs() or []
        except Exception:
            outputs = []
        names = [o.get("name") for o in outputs if o.get("name")]
        if len(here) == 1:
            names = [n for n in names if n not in here]
        main = self._main

        def back():
            if self.popover is not None and main is not None:
                self.popover.set_child(main)

        rows = [self._row("Back", "go-previous-symbolic", back, keep_open=True)]
        for name in names:
            rows.append(
                self._row(
                    name,
                    "video-display-symbolic",
                    lambda name=name: self._send(ids, name),
                )
            )
        rows.append(self._row("New Output", "list-add-symbolic", lambda: self._send_to_new(ids)))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for row in rows:
            box.append(row)
        self.popover.set_child(box)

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

    def _audio_rows(self, states):
        """Mute / Unmute rows, only for windows whose app has playback streams."""
        pids = [state.get("pid") for _, state in states]
        audio = self.audio
        muted, unmuted = audio.state(pids)
        rows = []
        if unmuted:
            rows.append(
                self._row(
                    "Mute Audio",
                    "audio-volume-muted-symbolic",
                    lambda: audio.set_mute(pids, True),
                )
            )
        if muted:
            rows.append(
                self._row(
                    "Unmute Audio",
                    "audio-volume-high-symbolic",
                    lambda: audio.set_mute(pids, False),
                )
            )
        return rows
