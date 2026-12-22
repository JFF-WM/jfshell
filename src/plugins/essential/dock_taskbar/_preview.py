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
A capsule of the bar (a whole container) opens a grid with a card per window, each
with a picture of that window alone, also of the tabs that are not shown.
A card whose window plays sound carries a speaker badge (crossed out when the
sound is muted) that follows PulseAudio while the popover is open.
"""

import os
import time

from ._model import BOX, box_is_tiled, card_audio, container_id, preview_views


class DockTaskbarPreview:
    """Hover popover with a card per window of the hovered icon."""

    # Wait before a preview opens in place of another one (moving along the bar).
    SWITCH_DELAY_MS = 60
    # Wait before a preview closes: time to cross the gap onto the popover.
    LEAVE_DELAY_MS = 350
    # The grid of a container: cards in a row, most cards, and the size of a picture.
    BOX_COLUMNS = 4
    BOX_LIMIT = 16
    BOX_PICTURE = (190, 118)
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
        # view id -> Gtk.Picture currently shown, for the refresh.
        self._pictures = {}
        # view id -> speaker badge of its card, for the audio refresh.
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
        self._hide_id = GLib.timeout_add(self.LEAVE_DELAY_MS, self._hide_later)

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

    def _fetch(self, view_id, scale, box=False):
        """A texture of one window, or None. Runs on a worker thread.

        The picture is decoded into memory and its file is deleted right away,
        so no picture outlives the frame it carries (also when the preview was
        closed while the request was running).
        """
        from gi.repository import Gdk, GLib

        cfg = self.plugin.config
        width, height = (
            self.BOX_PICTURE if box else (cfg.preview_width, cfg.preview_height)
        )
        thumb = self.plugin.ipc.get_window_thumbnail(
            view_id,
            max(1, int(width * scale)),
            max(1, int(height * scale)),
            raw=True,
            **({"own": True} if box else {}),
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
        scale = max(1, button.get_scale_factor())
        self.plugin.run_in_thread(
            self._load,
            button,
            entry.key,
            views,
            self._generation,
            scale,
            entry.kind == BOX,
        )
        return False

    def _load(self, button, key, views, generation, scale, box=False):
        from gi.repository import GLib

        try:
            cards = [
                (view, self._fetch(view.get("id"), scale, box)) for view in views
            ]
        except Exception as e:
            self.plugin.logger.debug(f"Preview load failed: {e}")
            return
        if cards:
            GLib.idle_add(self._present, button, key, generation, cards, scale)

    def refresh_if_changed(self, key, views):
        """Rebuilds the open thumbnails when the windows of their group changed."""
        if not self.is_visible() or self.key != key or self.button is None:
            return
        shown = tuple(
            v.get("id") for v in self._shown_views(self.plugin.entry_map[key])
        )
        if shown != self._ids:
            if shown:
                self._start_load(self.button)
            else:
                self.hide()

    # --- showing (GTK thread) ---

    def _present(self, button, key, generation, cards, scale):
        """Builds and opens the popover once the pictures are ready."""
        from gi.repository import Gtk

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
        self._release_popover()
        self._pictures = {}
        self._audio_badges = {}
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        if entry.kind == BOX:
            row = self._build_box(entry, cards, scale)
        else:
            for view, texture in cards:
                row.append(self._build_card(entry, view, texture, scale))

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
        popover.set_child(row)
        popover.set_parent(button)
        self.popover = popover
        self.button = button
        self.key = key
        self._ids = tuple(v.get("id") for v, _ in cards)
        self.refresh_audio()
        # The thumbnails replace the tooltip while they are open.
        button.set_has_tooltip(False)
        popover.popup()
        self._start_refresh()
        return False

    def _build_box(self, entry, cards, scale):
        """The panel of a container: its name, and a grid with a card per window."""
        from gi.repository import Gtk, Pango

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.add_css_class("dock-preview-box-header")
        name = Gtk.Label(label=self.plugin.name_for(entry))
        name.set_xalign(0)
        name.set_hexpand(True)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.add_css_class("dock-preview-box-name")
        kind = "tiles" if box_is_tiled(entry.views) else "tabs"
        text = f"{len(entry.views)} {kind}"
        rest = len(entry.views) - len(cards)
        if rest > 0:
            text += f", {rest} not shown"
        count = Gtk.Label(label=text)
        count.add_css_class("dim-label")
        header.append(name)
        header.append(count)
        panel.append(header)
        grid = Gtk.Grid(row_spacing=4, column_spacing=4)
        tabs = {tab.views[0].get("id"): tab for tab in entry.tabs}
        for i, (view, texture) in enumerate(cards):
            tab = tabs.get(view.get("id"))
            if tab is not None:
                card = self._build_card(tab, view, texture, scale, box=True)
                grid.attach(card, i % self.BOX_COLUMNS, i // self.BOX_COLUMNS, 1, 1)
        panel.append(grid)
        return panel

    def _build_card(self, entry, view, texture, scale, box=False):
        from gi.repository import Gtk, Pango

        cfg = self.plugin.config
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("dock-preview-card")
        if view.get("is_focused"):
            card.add_css_class("focused")
        if view.get("frozen"):
            card.add_css_class("frozen")
        card.set_cursor_from_name("pointer")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        app_icon = Gtk.Image()
        self.plugin.ui._set_icon(app_icon, self.plugin.icon_for(entry), 16)
        title = Gtk.Label(label=view.get("title", "") or "")
        title.set_xalign(0)
        title.set_hexpand(True)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(12 if box else 24)
        title.add_css_class("dock-preview-title")
        close = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close.set_has_frame(False)
        close.add_css_class("dock-preview-close")
        close.connect("clicked", self._on_close_clicked, view)
        header.append(app_icon)
        header.append(title)
        header.append(self._audio_badge(view))
        badge = None if box else self._container_badge(entry, view)
        if badge is not None:
            card.add_css_class("in-container")
            title.set_max_width_chars(18)
            header.append(badge)
        header.append(close)
        card.append(header)

        if texture is not None:
            body = Gtk.Picture.new_for_paintable(texture)
            body.set_can_shrink(False)
            body.set_halign(Gtk.Align.CENTER)
            body.add_css_class("dock-preview-picture")
            self._fit(body, texture, scale)
            self._pictures[view.get("id")] = body
        else:
            # jff cannot draw this window (or has no thumbnail command): show its icon.
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            body.add_css_class("dock-preview-placeholder")
            body.set_size_request(
                *(
                    self.BOX_PICTURE
                    if box
                    else (min(cfg.preview_width, 200), min(cfg.preview_height, 120))
                )
            )
            big = Gtk.Image()
            self.plugin.ui._set_icon(big, self.plugin.icon_for(entry), 64)
            big.set_hexpand(True)
            big.set_vexpand(True)
            body.append(big)
        if box:
            # Windows have different shapes, the cards of a grid one size.
            frame = Gtk.CenterBox(orientation=Gtk.Orientation.VERTICAL)
            frame.set_size_request(*self.BOX_PICTURE)
            frame.set_center_widget(body)
            body = frame
        card.append(body)

        click = Gtk.GestureClick(button=1)
        click.connect("released", self._on_card_clicked, view)
        card.add_controller(click)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_card_right_click, view)
        card.add_controller(right)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_, v=view: self._peek(v, True))
        motion.connect("leave", lambda *_, v=view: self._peek(v, False))
        card.add_controller(motion)
        return card

    def _audio_badge(self, view):
        """A speaker badge for the card of ``view``, hidden until it plays sound."""
        from gi.repository import Gtk

        badge = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        badge.set_pixel_size(12)
        badge.set_valign(Gtk.Align.CENTER)
        badge.add_css_class("dock-preview-audio")
        badge.set_visible(False)
        self._audio_badges[view.get("id")] = badge
        return badge

    @staticmethod
    def _set_audio(badge, playing, muted):
        """Shows a card's speaker badge: sound is playing, or playing but muted."""
        state = (playing, muted)
        if getattr(badge, "_audio_state", None) == state:
            return
        badge._audio_state = state  # pyright: ignore
        badge.set_visible(playing or muted)
        badge.set_from_icon_name(
            "audio-volume-muted-symbolic" if muted else "audio-volume-high-symbolic"
        )
        badge.set_tooltip_text("Muted" if muted else "Playing audio")
        if muted:
            badge.add_css_class("muted")
        else:
            badge.remove_css_class("muted")

    def refresh_audio(self):
        """Updates the speaker badges of the open thumbnails from PulseAudio."""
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
            self._set_audio(badge, *flags.get(view_id, (False, False)))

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

    def _on_card_clicked(self, gesture, n_press, x, y, view):
        """Focuses the window of a clicked card and closes the preview."""
        self.hide()
        self.plugin.focus_view(view)

    def _on_card_right_click(self, gesture, n_press, x, y, view):
        self.plugin.menu.show_window(gesture.get_widget(), x, y, view)

    def _on_close_clicked(self, button, view):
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

    @staticmethod
    def _fit(picture, texture, scale):
        """Sizes a picture to its texture in logical pixels (the texture is at device scale)."""
        picture.set_size_request(
            max(1, texture.get_width() // scale), max(1, texture.get_height() // scale)
        )

    # --- live refresh ---

    def _start_refresh(self):
        from gi.repository import GLib

        self._cancel_timer("_refresh_id")
        fps = int(self.plugin.config.preview_fps)
        entry = self.plugin.entry_map.get(self.key)
        if fps > 0 and entry is not None and entry.kind == BOX:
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
            scale = max(1, button.get_scale_factor())
            self.plugin.run_in_thread(
                self._refresh_pictures,
                self._generation,
                list(self._pictures),
                scale,
                str(self.key).startswith("box:"),
            )
        return True

    def _refresh_pictures(self, generation, view_ids, scale, box=False):
        from gi.repository import GLib

        try:
            fresh = {}
            for view_id in view_ids:
                texture = self._fetch(view_id, scale, box)
                if texture is not None:
                    fresh[view_id] = texture
            GLib.idle_add(self._apply_refresh, generation, fresh, scale)
        except Exception as e:
            self.plugin.logger.debug(f"Preview refresh failed: {e}")
            self._refreshing = False

    def _apply_refresh(self, generation, fresh, scale):
        self._refreshing = False
        if generation != self._generation:
            return False
        self._count_frame()
        for view_id, texture in fresh.items():
            picture = self._pictures.get(view_id)
            if picture is not None:
                picture.set_paintable(texture)
                self._fit(picture, texture, scale)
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
        self._ids = ()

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
        self._release_popover()

    def destroy(self):
        """Plugin shutdown."""
        self.hide()
