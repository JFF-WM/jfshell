"""Hover thumbnails of the dock taskbar.

Hovering an icon for a moment opens a popover with one card per window of the
group: a live picture, the window title and a close button. Clicking a card
focuses that window. The pictures come from jff's ``window-thumbnail`` IPC
command and are redrawn while the popover is open, at up to ``preview.fps``
frames per second (a frame is skipped while the previous one is still being
fetched, so a slow compositor lowers the rate instead of piling up requests).
All IPC and image decoding runs on worker threads, so hovering never blocks
the panel. When jff cannot draw a window, its card shows the app icon instead.
A card of a window that is in a jff container carries a badge with the name of
the container (or "Container") and how many windows it holds, so two windows of
one app, one in a container and one outside, can be told apart.
A capsule of the bar (a whole container) opens as one window: its tabs with the
picture of the one pointed at, or its tiles at their places.
A card whose window plays sound has a button to mute it, which follows PulseAudio
while the popover is open. The widgets are in ``_preview_view.py``.
"""

import os
import time

from ._model import BOX, card_audio, container_id, preview_views, tile_places


class DockTaskbarPreview:
    """Hover popover with a card per window of the hovered icon."""

    # Wait before a preview opens in place of another one (moving along the bar).
    SWITCH_DELAY_MS = 60
    # Wait before a preview closes: time to cross the gap onto the popover.
    LEAVE_DELAY_MS = 350
    # The same right after a window in it closed: the popover changed its size
    # under the pointer, which counts as leaving it.
    REBUILT_DELAY_MS = 2000
    # Most windows of a container, and the room for its picture.
    BOX_LIMIT = 16
    BOX_ROOM = (440, 270)
    # A narrower or lower window gets a tile of this size, with room around it.
    LEAST_TILE = (190, 110)
    # Where the popover sits relative to the button, per panel position.
    POSITIONS = {"bottom": "TOP", "top": "BOTTOM"}

    def __init__(self, plugin_instance):
        """Initializes the preview handler.

        Args:
            plugin_instance: The DockTaskbarPlugin instance.
        """
        self.plugin = plugin_instance
        self.popover = None
        self.button = None
        self.key = None
        self._ids = ()
        self._rooms_shown = {}
        self._rebuilt = 0.0
        self._show_id = 0
        self._hide_id = 0
        self._refresh_id = 0
        # Bumped whenever the preview is cancelled, so late worker results are dropped.
        self._generation = 0
        self._refreshing = False
        self._frames = 0
        self._frames_since = 0.0
        # Kept open while a context menu of one of its cards is up.
        self._held = False
        # view id -> Thumb currently shown, for the refresh.
        self._pictures = {}
        # The open container with tabs, and the tab it was left at.
        self._tabbed = None
        self._opened = None
        # view id -> sound button of its card, for the audio refresh.
        self._audio_badges = {}
        # The window dimmed by hovering its card, restored when leaving.
        self._effect_view = None

    # --- state ---

    def _enabled(self):
        return bool(self.plugin.config.preview_enabled)

    def is_visible(self):
        """Whether a preview is on screen."""
        return bool(self.popover and self.popover.get_visible())

    def _cancel_timer(self, name):
        from gi.repository import GLib

        source = getattr(self, name)
        if source:
            GLib.source_remove(source)
            setattr(self, name, 0)

    def _entry_of(self, button):
        return self.plugin.entry_map.get(getattr(button, "entry_key", None))

    # --- hover entry points ---

    def on_enter(self, button):
        """Pointer entered an icon: open its thumbnails after a short wait."""
        from gi.repository import GLib

        entry = self._entry_of(button)
        if not self._enabled() or entry is None or not entry.running:
            return
        if self.plugin.menu.is_open():
            return
        self._cancel_timer("_hide_id")
        if self.is_visible() and self.button is button:
            return
        self._cancel_timer("_show_id")
        delay = (
            self.SWITCH_DELAY_MS
            if self.is_visible()
            else max(0, int(self.plugin.config.preview_delay))
        )
        self._show_id = GLib.timeout_add(delay, self._start_load, button)

    def on_leave(self, button):
        """Pointer left an icon: close its thumbnails shortly, or drop a pending load."""
        self._cancel_timer("_show_id")
        if self.is_visible() and self.button is button:
            self._cancel_timer("_hide_id")
            self._schedule_hide()
        elif self.button is None or self.button is button:
            # Nothing on screen yet: cancel a load that is still running.
            self._generation += 1

    def _schedule_hide(self):
        from gi.repository import GLib

        if self._held:
            return
        self._cancel_timer("_hide_id")
        rebuilt = time.monotonic() - self._rebuilt < 0.6
        delay = self.REBUILT_DELAY_MS if rebuilt else self.LEAVE_DELAY_MS
        self._hide_id = GLib.timeout_add(delay, self._hide_later)

    def _hide_later(self):
        self._hide_id = 0
        self.hide()
        return False

    def hold(self):
        """Keeps the thumbnails open (a context menu of a card is showing)."""
        self._held = True
        self._cancel_timer("_hide_id")

    def release(self):
        """Lets the thumbnails close again once the pointer is away."""
        self._held = False
        if self.is_visible():
            self._schedule_hide()

    def _shown_views(self, entry):
        """The windows of an entry that get a card."""
        if entry.kind == BOX:
            return entry.views[: self.BOX_LIMIT]
        return preview_views(entry.views, self.plugin.config.preview_max_windows)

    # --- loading (worker thread) ---

    def _places(self, entry):
        """See ``tile_places``; None for anything but a tiled container."""
        if entry.kind != BOX:
            return None
        return tile_places(self._shown_views(entry), self.BOX_ROOM)

    def _rooms(self, entry):
        """view id -> the room for its picture."""
        views = self._shown_views(entry)
        cfg = self.plugin.config
        room = (cfg.preview_width, cfg.preview_height)
        tiled = self._places(entry)
        if tiled:
            return {i: place[2:] for i, place in tiled[1].items()}
        if entry.kind == BOX:
            room = self.BOX_ROOM
        return {view.get("id"): room for view in views}

    def _fetch(self, view_id, scale, room, own=False):
        """A texture of one window, or None. Runs on a worker thread.

        The picture is decoded into memory and its file is deleted right away,
        so no picture outlives the frame it carries (also when the preview was
        closed while the request was running).
        """
        from gi.repository import Gdk, GLib

        thumb = self.plugin.ipc.get_window_thumbnail(
            view_id,
            max(1, int(room[0] * scale)),
            max(1, int(room[1] * scale)),
            raw=True,
            **({"own": True} if own else {}),
        )
        if not thumb:
            return None
        try:
            if thumb["format"] == "rgba":
                with open(thumb["path"], "rb") as file:
                    pixels = file.read()
                width, height = thumb["width"], thumb["height"]
                if len(pixels) != width * height * 4:
                    return None
                return Gdk.MemoryTexture.new(
                    width,
                    height,
                    Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED,
                    GLib.Bytes.new(pixels),
                    width * 4,
                )
            return Gdk.Texture.new_from_filename(thumb["path"])
        except Exception:
            return None
        finally:
            try:
                os.unlink(thumb["path"])
            except OSError:
                pass

    def _start_load(self, button):
        """Timer callback on the GTK thread: fetch the pictures in the background."""
        self._show_id = 0
        entry = self._entry_of(button)
        if entry is None or not entry.running:
            return False
        self._generation += 1
        views = self._shown_views(entry)
        rooms = self._rooms(entry)
        first = views
        if entry.kind == BOX and self._places(entry) is None:
            # Only one tab shows; the others are fetched once it is open.
            kept = self._opened if self.key == entry.key else None
            opened = next((v for v in views if v.get("id") == kept), None)
            opened = opened or self._front_of(entry, views)
            self._opened = opened.get("id")
            first = [opened]
        self.plugin.run_in_thread(
            self._load,
            button,
            entry.key,
            [v.get("id") for v in first],
            rooms,
            self._generation,
            max(1, button.get_scale_factor()),
            entry.kind == BOX,
        )
        return False

    @staticmethod
    def _front_of(entry, views):
        """The window in front in a container."""
        focused = next((v for v in views if v.get("is_focused")), None)
        front = next((v for v in views if v.get("id") == entry.front), None)
        return focused or front or views[0]

    def _load(self, button, key, first, rooms, generation, scale, own):
        """Thread: the pictures that show at once."""
        from gi.repository import GLib

        try:
            textures = {i: self._fetch(i, scale, rooms[i], own) for i in first}
        except Exception as e:
            self.plugin.logger.debug(f"Preview load failed: {e}")
            return
        GLib.idle_add(self._present, button, key, generation, textures, rooms, scale)

    def _signature(self, entry):
        """What the open thumbnails are built from."""
        ids = tuple(v.get("id") for v in self._shown_views(entry))
        tiled = self._places(entry)
        return ids, tuple(sorted(tiled[1].items())) if tiled else ()

    def refresh_if_changed(self, key, views):
        """Rebuilds the open thumbnails when the windows of their group changed."""
        if not self.is_visible() or self.key != key or self.button is None:
            return
        shown = self._signature(self.plugin.entry_map[key])
        if shown != self._ids:
            if shown[0]:
                self._start_load(self.button)
            else:
                self.hide()

    # --- showing (GTK thread) ---

    def _present(self, button, key, generation, textures, rooms, scale):
        """Shows the thumbnails once the pictures are ready."""
        entry = self._entry_of(button)
        if generation != self._generation or entry is None or entry.key != key:
            return False
        if self.plugin.menu.is_open():
            return False

        # The card under the pointer is about to disappear without a leave event.
        try:
            self._clear_effect()
        except Exception as e:
            self.plugin.logger.debug(f"Preview effect reset failed: {e}")
        self._pictures = {}
        self._audio_badges = {}
        shown = [v for v in self._shown_views(entry) if v.get("id") in rooms]
        if not shown:
            return False
        content = self._build(entry, shown, textures, rooms, scale)
        self._ids = self._signature(entry)
        self._rooms_shown = rooms
        if not (self.is_visible() and self.button is button and self.key == key):
            self._release_popover()
            self._open_popover(button, key)
        else:
            self._rebuilt = time.monotonic()
        self.popover.set_child(content)
        self.refresh_audio()
        self.popover.popup()
        self._start_refresh()
        self._fetch_rest(scale)
        return False

    def _open_popover(self, button, key):
        """A new, empty popover on ``button``."""
        from gi.repository import Gtk

        popover = Gtk.Popover()
        popover.add_css_class("dock-preview")
        popover.set_has_arrow(False)
        popover.set_autohide(False)
        popover.set_can_target(True)
        popover.set_focusable(False)
        # Keep it open while the pointer is on it, close when it leaves.
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: self._cancel_timer("_hide_id"))
        motion.connect("leave", lambda *_: self._schedule_hide())
        popover.add_controller(motion)
        popover.set_position(self._position())
        popover.set_parent(button)
        self.popover = popover
        self.button = button
        self.key = key
        # The thumbnails replace the tooltip while they are open.
        button.set_has_tooltip(False)

    def _build(self, entry, views, textures, rooms, scale):
        """The thumbnails of an entry: tiles, or a container as one window."""
        from gi.repository import Gtk

        from ._preview_view import Actions, Tile, TiledBox

        actions = Actions(
            focus=self._on_card_clicked,
            close=self._on_close_clicked,
            mute=self._on_mute_clicked,
            menu=self.plugin.menu.show_window,
            peek=self._peek,
        )
        self._tabbed = None
        if entry.kind == BOX:
            tiled = self._places(entry)
            if tiled is None:
                return self._build_tabbed(entry, views, textures, rooms, scale, actions)
            front = self._front_of(entry, views).get("id")
            tiles = []
            for view in views:
                x, y, *size = tiled[1][view.get("id")]
                tiles.append(
                    (self._tile(Tile, entry, view, size, textures, actions, front), x, y)
                )
            return self._with_name(entry, views, TiledBox(tiled[0], tiles))

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        front = next((v.get("id") for v in views if v.get("is_focused")), None)
        sizes = {
            view.get("id"): self._shape(textures.get(view.get("id")), rooms, view, scale)
            for view in views
        }
        height = max(size[1] for size in sizes.values())
        for view in views:
            size = (sizes[view.get("id")][0], height)
            row.append(self._tile(Tile, entry, view, size, textures, actions, front))
        return row

    def _shape(self, texture, rooms, view, scale):
        """The size of a tile, from its picture (which is at device scale)."""
        room = rooms[view.get("id")]
        if texture is None:
            return min(room[0], 200), min(room[1], 120)
        return tuple(
            max(side // scale, min(least, most))
            for side, least, most in zip(
                (texture.get_width(), texture.get_height()), self.LEAST_TILE, room
            )
        )

    def _window(self, entry, view):
        from ._preview_view import Window

        tab = next(
            (t for t in entry.tabs if t.views[0].get("id") == view.get("id")), entry
        )
        icon = self.plugin.icon_for(tab)
        return Window(
            view,
            view.get("title") or self.plugin.window_name(view) or "",
            lambda image, size: self.plugin.ui._set_icon(image, icon, size),
        )

    def _tile(self, make, entry, view, size, textures, actions, front):
        view_id = view.get("id")
        note = None if entry.kind == BOX else self._container_badge(entry, view)
        tile = make(
            self._window(entry, view),
            tuple(size),
            textures.get(view_id),
            actions,
            view_id == front,
            note,
            cover=entry.kind == BOX,
        )
        if not tile.thumb.empty:
            self._pictures[view_id] = tile.thumb
        self._audio_badges[view_id] = tile.sound
        return tile

    def _build_tabbed(self, entry, views, textures, rooms, scale, actions):
        from ._preview_view import TabbedBox

        texture = textures.get(self._opened)
        size = self.BOX_ROOM
        if texture is not None:
            size = self._shape(texture, rooms, {"id": self._opened}, scale)
        box = TabbedBox(
            [self._window(entry, view) for view in views],
            size,
            textures,
            actions,
            self._front_of(entry, views).get("id"),
            self._opened,
            self._on_tab_opened,
        )
        self._tabbed = box
        self._pictures = dict(box.thumbs)
        self._audio_badges = {i: tab.sound for i, tab in box.tabs.items()}
        return self._with_name(entry, views, box)

    def _with_name(self, entry, views, content):
        """Adds the name of a container that has one, and what did not fit."""
        from gi.repository import Gtk, Pango

        rest = len(entry.views) - len(views)
        if not entry.name and not rest:
            return content
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.add_css_class("dock-preview-box-header")
        name = Gtk.Label(label=self.plugin.name_for(entry), xalign=0, hexpand=True)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.add_css_class("dock-preview-box-name")
        header.append(name)
        if rest:
            more = Gtk.Label(label=f"{rest} more")
            more.add_css_class("dim-label")
            header.append(more)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        panel.append(header)
        panel.append(content)
        return panel

    def _on_tab_opened(self, view_id):
        self._opened = view_id

    def _fetch_rest(self, scale):
        """The pictures of the tabs that are not open yet."""
        if self._tabbed is None:
            return
        missing = [i for i, thumb in self._pictures.items() if thumb.empty]
        if missing:
            self.plugin.run_in_thread(
                self._refresh_pictures,
                self._generation,
                missing,
                dict(self._rooms_shown),
                scale,
                True,
                False,
            )

    def refresh_audio(self):
        """Updates the sound buttons of the open thumbnails from PulseAudio."""
        cfg = self.plugin.config
        entry = self.plugin.entry_map.get(self.key)
        if not self._audio_badges or entry is None:
            return
        flags = {}
        if cfg.show_audio_indicator and entry.kind == BOX:
            flags = self.plugin.audio.view_flags(entry.views)
        elif cfg.show_audio_indicator:
            flags = card_audio(
                entry.views,
                self.plugin.audio.view_flags(entry.views),
                cfg.preview_max_windows,
            )
        for view_id, badge in self._audio_badges.items():
            badge.show_state(*flags.get(view_id, (False, False)))

    @staticmethod
    def _container_badge(entry, view):
        """A badge for a window that is in a jff container, else None.

        It shows the container's name (``Container`` when it has none) and, when
        the container holds more than one window, how many. The card's picture
        is the whole container, as jff draws it as one.
        """
        from gi.repository import Gtk, Pango

        cid = container_id(view)
        if cid is None:
            return None
        info = view.get("container")
        name = (info.get("name") if isinstance(info, dict) else None) or ""
        name = str(name).strip()
        count = sum(1 for v in entry.views if container_id(v) == cid)
        text = name or "Container"
        if count > 1:
            text = f"{text} \u00b7 {count}"
        badge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        badge.add_css_class("dock-preview-badge")
        badge.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name("view-grid-symbolic")
        icon.set_pixel_size(12)
        label = Gtk.Label(label=text)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(14)
        label.add_css_class("dock-preview-badge-label")
        badge.append(icon)
        badge.append(label)
        badge.set_tooltip_text(
            f"In a container with {count} windows"
            if count > 1
            else "In a container"
        )
        return badge

    def _on_card_clicked(self, view):
        """Focuses the window of a clicked card and closes the preview."""
        self.hide()
        self.plugin.focus_view(view)

    def _on_mute_clicked(self, view):
        """Mutes what a card plays, or gives it its sound back."""
        entry = self.plugin.entry_map.get(self.key)
        if entry is None:
            return
        views = [view]
        cid = container_id(view)
        if entry.kind != BOX and cid is not None:
            views = [v for v in entry.views if container_id(v) == cid]
        self.plugin.run_in_thread(self._toggle_mute, [v.get("pid") for v in views])

    def _toggle_mute(self, pids):
        from gi.repository import GLib

        audio = self.plugin.audio
        _muted, audible = audio.state(pids)
        audio.set_mute(pids, audible)
        GLib.idle_add(lambda: (self.refresh_audio(), False)[1])

    def _on_close_clicked(self, view):
        """Asks the window to close; the preview follows the window list."""
        self._peek(view, False)
        self.plugin.close_view(view)

    def _peek(self, view, on):
        """Dims the window of the hovered card, so it stands out on the screen."""
        helper = self.plugin.compositor_helper
        try:
            if on:
                self._clear_effect()
                helper.view_focus_effect_selected(view, 0.9, True)
                self._effect_view = view
            elif self._effect_view is not None and self._effect_view.get(
                "id"
            ) == view.get("id"):
                self._clear_effect()
        except Exception as e:
            self.plugin.logger.debug(f"Preview peek failed: {e}")

    def _clear_effect(self):
        view, self._effect_view = self._effect_view, None
        if view is not None:
            self.plugin.compositor_helper.view_focus_effect_selected(
                view, selected=False
            )

    def _position(self):
        from gi.repository import Gtk

        name = self.POSITIONS.get(self.plugin.position, "TOP")
        return getattr(Gtk.PositionType, name)

    # --- live refresh ---

    def _start_refresh(self):
        from gi.repository import GLib

        self._cancel_timer("_refresh_id")
        fps = int(self.plugin.config.preview_fps)
        entry = self.plugin.entry_map.get(self.key)
        if fps > 0 and entry is not None and entry.kind == BOX and not self._tabbed:
            # A picture per window: many at the full rate keep the compositor busy.
            fps = max(2, min(fps, 2 * fps // max(1, len(self._pictures))))
        self._frames = 0
        self._frames_since = time.monotonic()
        if fps > 0 and self._pictures:
            self._refresh_id = GLib.timeout_add(
                max(1, round(1000 / fps)), self._refresh
            )

    def _refresh(self):
        """Timer callback: redraw the open preview, or close it if its button is gone."""
        button = self.button
        if (
            not self.is_visible()
            or button is None
            or not button.get_visible()
            or button not in self.plugin.all_widgets()
        ):
            self._refresh_id = 0
            self.hide()
            return False
        if not self._refreshing:
            self._refreshing = True
            shown = [self._tabbed.opened] if self._tabbed else list(self._pictures)
            self.plugin.run_in_thread(
                self._refresh_pictures,
                self._generation,
                shown,
                dict(self._rooms_shown),
                max(1, button.get_scale_factor()),
                str(self.key).startswith("box:"),
            )
        return True

    def _refresh_pictures(self, generation, view_ids, rooms, scale, own, live=True):
        """Thread. ``live`` is False for pictures fetched once, beside the timer."""
        from gi.repository import GLib

        try:
            for view_id in view_ids:
                if generation != self._generation:
                    break
                texture = self._fetch(view_id, scale, rooms[view_id], own)
                if texture is not None:
                    GLib.idle_add(self._apply_refresh, generation, view_id, texture)
        except Exception as e:
            self.plugin.logger.debug(f"Preview refresh failed: {e}")
        if live:
            GLib.idle_add(self._refresh_done, generation)

    def _apply_refresh(self, generation, view_id, texture):
        picture = self._pictures.get(view_id)
        if generation == self._generation and picture is not None:
            picture.show_picture(texture)
        return False

    def _refresh_done(self, generation):
        self._refreshing = False
        if generation == self._generation:
            self._count_frame()
        return False

    def _count_frame(self):
        """Logs the rate the preview really reaches (debug level), for tuning ``fps``."""
        self._frames += 1
        now = time.monotonic()
        if now - self._frames_since >= 2.0:
            self.plugin.logger.debug(
                f"Dock preview: {self._frames / (now - self._frames_since):.1f} fps"
            )
            self._frames = 0
            self._frames_since = now

    # --- closing ---

    def _release_popover(self):
        if self.popover is not None:
            self.popover.popdown()
            self.popover.unparent()
            self.popover = None
        if self.button is not None:
            self.button.set_has_tooltip(True)
            self.button = None
        self.key = None

    def forget(self, widget):
        """A button is being removed: close the preview if it hangs on it."""
        if self.button is widget:
            self.hide()

    def hide(self):
        """Closes the preview and cancels anything still pending."""
        self._cancel_timer("_show_id")
        self._cancel_timer("_hide_id")
        self._cancel_timer("_refresh_id")
        self._generation += 1
        self._refreshing = False
        self._held = False
        try:
            self._clear_effect()
        except Exception as e:
            self.plugin.logger.debug(f"Preview effect reset failed: {e}")
        self._pictures = {}
        self._audio_badges = {}
        self._tabbed = None
        self._release_popover()

    def destroy(self):
        """Plugin shutdown."""
        self.hide()
