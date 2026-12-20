def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.desktop",
        "name": "Desktop",
        "version": "1.0.0",
        "enabled": True,
        "container": "background",
        # No widget is needed for the first paint of the panel.
        "defer_start": True,
        "deps": ["css_generator", "event_manager"],
        "description": (
            "A desktop layer below every window: the icons of the Desktop folder, "
            "home and trash on a grid, with selection, drag and drop, rename, "
            "cut/copy/paste and a context menu. It reserves no screen space. It shows "
            "only while the overview is closed and no window covers the workspace."
        ),
    }


def get_plugin_class():
    import json
    import os
    import shlex
    import shutil
    import subprocess

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # pyright: ignore

    from src.core.compositor.ipc import jff_msg
    from src.core.create_panel import get_monitor_info, get_target_monitor
    from src.plugins.core._base import BasePlugin

    from ._layout import (
        CELL_GAP,
        CELL_TOP_PAD,
        DEFAULT_ICON_SIZE,
        SORT_KEYS,
        VIEW_SIZES,
        DesktopEntry,
        assign_cells,
        cell_at,
        cell_origin,
        cell_size,
        desktop_exposed,
        make_grid,
        navigate,
        nearest_free_cell,
        normalize_rect,
        range_between,
        rubber_band_hits,
        sort_entries,
        split_rename,
        transfer_command,
        unique_name,
        validate_new_name,
        view_name_for_size,
    )

    NAMESPACE = "JFShell-Desktop"
    SCAN_DELAY_MS = 150
    SAVE_DELAY_MS = 400
    MONITOR_DELAY_MS = 500
    # The desktop follows the overview, the workspace and the windows. A burst of
    # events makes one check; the slow recheck catches what jff sends no event
    # for (a window minimized or restored).
    VISIBILITY_DELAY_MS = 60
    VISIBILITY_RECHECK_MS = 1000
    VISIBILITY_EVENTS = (
        "overview-changed",
        "workspace-changed",
        "view-mapped",
        "view-unmapped",
        "view-focused",
        "view-state-changed",
        "view-workspace-changed",
    )
    DRAG_THRESHOLD = 5
    FILE_ATTRIBUTES = (
        "standard::name,standard::display-name,standard::type,standard::icon,"
        "standard::size,standard::content-type,standard::is-hidden,"
        "standard::is-backup,time::modified,thumbnail::path,thumbnail::failed"
    )
    TERMINALS = (
        "xdg-terminal-exec",
        "kitty",
        "foot",
        "alacritty",
        "wezterm",
        "gnome-terminal",
        "konsole",
        "xterm",
    )
    DEFAULTS = {
        "icon_size": DEFAULT_ICON_SIZE,
        "show_icons": True,
        "sort_by": "name",
        "auto_arrange": False,
        "show_home": True,
        "show_trash": True,
        "show_hidden": False,
        "label_lines": 2,
        "margin": 8,
        "extend_under_panels": False,
        "output": "",
        "folder": "",
        "terminal": "",
    }

    def as_int(value, fallback, low=None, high=None):
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            number = fallback
        if low is not None:
            number = max(number, low)
        if high is not None:
            number = min(number, high)
        return number

    def as_bool(value, fallback):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        if value is None:
            return fallback
        return bool(value)

    class DesktopItem:
        """The widgets of one icon. Purely visual: all pointer input is handled
        by the desktop itself, so the box does not take part in picking."""

        def __init__(self, icon_size, cell_w, cell_h, lines):
            self.sig = None
            self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=CELL_GAP)
            self.box.add_css_class("desktop-item")
            self.box.set_size_request(cell_w, cell_h)
            self.box.set_can_target(False)

            self.image = Gtk.Image()
            self.image.set_pixel_size(icon_size)
            self.image.set_halign(Gtk.Align.CENTER)
            self.image.set_margin_top(CELL_TOP_PAD)
            self.image.add_css_class("desktop-item-icon")

            self.label = Gtk.Label()
            self.label.set_halign(Gtk.Align.CENTER)
            self.label.set_justify(Gtk.Justification.CENTER)
            self.label.set_wrap(True)
            self.label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            self.label.set_ellipsize(Pango.EllipsizeMode.END)
            self.label.set_lines(max(lines, 1))
            self.label.set_max_width_chars(max(8, (cell_w - 8) // 7))
            self.label.set_size_request(cell_w - 10, -1)
            self.label.add_css_class("desktop-item-label")

            self.box.append(self.image)
            self.box.append(self.label)

        def update(self, entry, payload):
            icon = payload.get("icon")
            sig = (
                entry.name,
                payload.get("icon_name"),
                payload.get("thumb"),
                icon.to_string() if icon is not None else None,
            )
            if sig == self.sig:
                return
            self.sig = sig
            self.label.set_text(entry.name)
            thumb = payload.get("thumb")
            if thumb and os.path.exists(thumb):
                self.image.set_from_file(thumb)
            elif icon is not None:
                self.image.set_from_gicon(icon)
            else:
                self.image.set_from_icon_name(
                    payload.get("icon_name") or "text-x-generic"
                )

        def _flag(self, name, on):
            if on:
                self.box.add_css_class(name)
            else:
                self.box.remove_css_class(name)

        def set_selected(self, on):
            self._flag("selected", on)

        def set_hover(self, on):
            self._flag("hover", on)

        def set_cut(self, on):
            self._flag("cut", on)

        def set_dragging(self, on):
            self._flag("dragging", on)

    class DesktopPlugin(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self._cfg = dict(DEFAULTS)
            self._window = None
            self._overlay = None
            self._fixed = None
            self._band = None
            self._popover = None
            self._actions = None
            self._editor = None
            self._generation = 0

            self._grid = None
            self._grid_size = None
            self._entries = {}
            self._payload = {}
            self._widgets = {}
            self._order = []
            self._cells = {}
            self._rects = {}
            self._positions = {}
            self._pending_cells = {}
            self._pending_rename = None

            self._selected = set()
            self._anchor = None
            self._focus_key = None
            self._hover = None
            self._renaming = None
            self._cut_paths = set()
            self._menu_cell = None

            self._press = None
            self._press_key = None
            self._drag_mode = "none"
            self._moved = False
            self._band_base = set()

            self._folder = ""
            self._monitors = []
            self._display_monitors = None
            self._display_handler = 0
            self._scan_id = 0
            self._save_id = 0
            self._monitor_id = 0

            self._exposed = True
            self._vis_id = 0
            self._recheck_id = 0
            self._vis_busy = False
            self._vis_again = False
            self._event_mgr = None

        # ------------------------------------------------------------------
        # Lifecycle
        # ------------------------------------------------------------------

        def on_start(self):
            self._register_settings()
            self._read_settings()
            self.logger.info(f"Desktop starting, folder: {self._folder}")
            self.plugins["css_generator"].install_css("desktop.css")
            self._load_positions()
            self._create_window()
            self.logger.info("Desktop layer created on the bottom layer.")
            self._follow_display()
            self._follow_visibility()
            self._refresh()

        def on_reload(self):
            """Config saved: pick up the new settings."""
            old = dict(self._cfg)
            old_folder = self._folder
            self._read_settings()
            new = self._cfg
            if self._window is None:
                return
            if old_folder != self._folder:
                # Watch the new folder at the next scan.
                for monitor in self._monitors:
                    monitor.cancel()
                self._monitors.clear()
            if old["output"] != new["output"] or (
                old["extend_under_panels"] != new["extend_under_panels"]
            ):
                self._rebuild_window()
                return
            rebuild = (old["icon_size"], old["label_lines"]) != (
                new["icon_size"],
                new["label_lines"],
            )
            self._apply_visibility()
            self._sync_widgets(rebuild=rebuild)
            self._relayout()
            self._sync_action_states()
            self._refresh()

        def on_stop(self):
            self._teardown()

        def on_disable(self):
            self._teardown()

        def _teardown(self):
            self._unfollow_display()
            self._unfollow_visibility()
            for monitor in self._monitors:
                try:
                    monitor.cancel()
                except Exception:
                    pass
            self._monitors.clear()
            for attr in ("_scan_id", "_save_id", "_monitor_id", "_vis_id", "_recheck_id"):
                source = getattr(self, attr)
                if source:
                    self.glib.source_remove(source)
                    setattr(self, attr, 0)
            if self._save_id == 0 and self._positions:
                self._save_positions()
            self._destroy_window()

        # ------------------------------------------------------------------
        # Settings
        # ------------------------------------------------------------------

        def _register_settings(self):
            hint = self.get_plugin_setting_add_hint
            hint(["icon_size"], DEFAULTS["icon_size"], "Icon size in pixels (view presets: 32, 48, 64).")
            hint(["show_icons"], DEFAULTS["show_icons"], "Show the icons on the desktop.")
            hint(["sort_by"], DEFAULTS["sort_by"], "Sort order: name, size, type or modified.")
            hint(["auto_arrange"], DEFAULTS["auto_arrange"], "Keep the icons packed in sort order instead of where they were dropped.")
            hint(["show_home"], DEFAULTS["show_home"], "Show the home folder icon.")
            hint(["show_trash"], DEFAULTS["show_trash"], "Show the Recycle Bin icon.")
            hint(["show_hidden"], DEFAULTS["show_hidden"], "Show hidden files of the desktop folder.")
            hint(["label_lines"], DEFAULTS["label_lines"], "Lines of text under an icon before the name is cut.")
            hint(["margin"], DEFAULTS["margin"], "Space around the icon grid in pixels.")
            hint(["extend_under_panels"], DEFAULTS["extend_under_panels"], "Let the desktop cover the space of the panels as well.")
            hint(["output"], DEFAULTS["output"], "Monitor connector that carries the desktop. Empty means the panel monitor.")
            hint(["folder"], DEFAULTS["folder"], "Folder shown as the desktop. Empty means the user's Desktop folder.")
            hint(["terminal"], DEFAULTS["terminal"], "Command of 'Open in Terminal'. Empty looks for a known terminal.")

        def _read_settings(self):
            get = self.get_plugin_setting
            cfg = {}
            for key, default in DEFAULTS.items():
                cfg[key] = get([key], default)
            cfg["icon_size"] = as_int(cfg["icon_size"], DEFAULT_ICON_SIZE, 16, 256)
            cfg["label_lines"] = as_int(cfg["label_lines"], 2, 1, 5)
            cfg["margin"] = as_int(cfg["margin"], 8, 0, 200)
            for key in (
                "show_icons",
                "auto_arrange",
                "show_home",
                "show_trash",
                "show_hidden",
                "extend_under_panels",
            ):
                cfg[key] = as_bool(cfg[key], DEFAULTS[key])
            if cfg["sort_by"] not in SORT_KEYS:
                cfg["sort_by"] = "name"
            for key in ("output", "folder", "terminal"):
                cfg[key] = str(cfg[key] or "")
            self._cfg = cfg
            self._folder = self._resolve_folder()

        def _update_setting(self, key, value, rebuild=False):
            self._cfg[key] = value
            self.set_plugin_setting([key], value)
            if key == "show_icons":
                self._apply_visibility()
            if rebuild:
                self._sync_widgets(rebuild=True)
            self._relayout()
            self._sync_action_states()
            self._save_positions_soon()

        def _resolve_folder(self):
            configured = self._cfg["folder"].strip()
            if configured:
                return os.path.abspath(os.path.expanduser(configured))
            special = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)
            return special or os.path.join(os.path.expanduser("~"), "Desktop")

        # ------------------------------------------------------------------
        # Window
        # ------------------------------------------------------------------

        def _target_monitor(self):
            monitors = get_monitor_info()
            name = self._cfg["output"].strip()
            if name and name in monitors:
                return monitors[name]
            return get_target_monitor(self.config_handler.config_data, monitors)

        def _create_window(self):
            ls = self.layer_shell
            window = Gtk.Window()
            window.set_title(NAMESPACE)
            window.add_css_class("desktop-window")
            # The theme's `background` class would paint an opaque rectangle.
            window.remove_css_class("background")

            ls.init_for_window(window)
            ls.set_namespace(window, NAMESPACE)
            # Below every window, above the wallpaper.
            ls.set_layer(window, ls.Layer.BOTTOM)
            for edge in (ls.Edge.TOP, ls.Edge.BOTTOM, ls.Edge.LEFT, ls.Edge.RIGHT):
                ls.set_anchor(window, edge, True)
            # No exclusive zone: the desktop never pushes a window aside.
            # 0 keeps it clear of the panels, -1 lets it run under them.
            ls.set_exclusive_zone(
                window, -1 if self._cfg["extend_under_panels"] else 0
            )
            ls.set_keyboard_mode(window, ls.KeyboardMode.ON_DEMAND)
            monitor = self._target_monitor()
            if monitor and "monitor" in monitor:
                ls.set_monitor(window, monitor["monitor"])

            overlay = Gtk.Overlay()
            overlay.set_focusable(True)
            area = Gtk.DrawingArea()
            area.set_hexpand(True)
            area.set_vexpand(True)
            area.connect("resize", self._on_resize)
            overlay.set_child(area)

            fixed = Gtk.Fixed()
            overlay.add_overlay(fixed)
            overlay.set_measure_overlay(fixed, False)

            band = Gtk.Box()
            band.add_css_class("desktop-selection-rect")
            band.set_can_target(False)
            band.set_visible(False)
            fixed.put(band, 0, 0)

            drag = Gtk.GestureDrag.new()
            drag.set_button(1)
            drag.connect("drag-begin", self._on_drag_begin)
            drag.connect("drag-update", self._on_drag_update)
            drag.connect("drag-end", self._on_drag_end)
            overlay.add_controller(drag)

            click = Gtk.GestureClick.new()
            click.set_button(0)
            click.connect("pressed", self._on_pressed)
            overlay.add_controller(click)

            motion = Gtk.EventControllerMotion.new()
            motion.connect("motion", self._on_motion)
            motion.connect("leave", self._on_leave)
            overlay.add_controller(motion)

            drop = Gtk.DropTarget.new(
                Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE
            )
            drop.connect("drop", self._on_drop)
            overlay.add_controller(drop)

            keys = Gtk.EventControllerKey.new()
            keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", self._on_key)
            window.add_controller(keys)

            popover = Gtk.PopoverMenu.new_from_model(Gio.Menu())
            popover.set_has_arrow(False)
            popover.set_halign(Gtk.Align.START)
            popover.set_parent(overlay)
            popover.connect("closed", self._on_menu_closed)

            window.set_child(overlay)
            self._window = window
            self._overlay = overlay
            self._fixed = fixed
            self._band = band
            self._popover = popover
            self._build_actions()
            self._apply_visibility()
            self._exposed = True
            window.present()

        def _destroy_window(self):
            self._generation += 1
            self._renaming = None
            self._editor = None
            if self._popover is not None:
                try:
                    self._popover.unparent()
                except Exception:
                    pass
            if self._window is not None:
                try:
                    self._window.destroy()
                except Exception as e:
                    self.logger.error(f"Desktop window not closed: {e}")
            self._window = self._overlay = self._fixed = self._band = None
            self._popover = None
            self._widgets.clear()
            self._cells.clear()
            self._rects.clear()
            self._selected.clear()
            self._grid = None
            self._grid_size = None
            self._hover = None

        def _rebuild_window(self):
            self._destroy_window()
            self._create_window()
            self._refresh()
            self._queue_visibility()

        def _apply_visibility(self):
            if self._fixed is None:
                return
            visible = self._icons_visible()
            self._fixed.set_visible(visible)
            if not visible:
                self._set_selection(set())
                self._set_hover(None)

        def _icons_visible(self):
            return bool(self._cfg["show_icons"])

        # ------------------------------------------------------------------
        # When the desktop is on screen
        # ------------------------------------------------------------------

        def _follow_visibility(self):
            """Check now, on every event that can change it, and now and then."""
            self._event_mgr = self.plugins.get("event_manager")
            if self._event_mgr is not None:
                for event in VISIBILITY_EVENTS:
                    self._event_mgr.subscribe_to_event(
                        event, self._queue_visibility, "desktop"
                    )
            if not self._recheck_id:
                self._recheck_id = self.glib.timeout_add(
                    VISIBILITY_RECHECK_MS, self._recheck_visibility
                )
            self._queue_visibility()

        def _unfollow_visibility(self):
            if self._event_mgr is not None:
                for event in VISIBILITY_EVENTS:
                    self._event_mgr.unsubscribe_from_event(
                        event, self._queue_visibility
                    )
            self._event_mgr = None

        def _recheck_visibility(self):
            if self._window is None:
                self._recheck_id = 0
                return False
            self._queue_visibility()
            return True

        def _queue_visibility(self, *_):
            """Check soon; a burst of events makes one check."""
            if self._vis_id or self._window is None:
                return
            self._vis_id = self.glib.timeout_add(
                VISIBILITY_DELAY_MS, self._start_visibility
            )

        def _start_visibility(self):
            self._vis_id = 0
            if self._window is None:
                return False
            if self._vis_busy:
                self._vis_again = True
                return False
            self._vis_busy = True
            self.run_in_thread(
                self._visibility_worker, self._generation, self._output_name()
            )
            return False

        def _output_name(self):
            """Connector of the monitor that carries the desktop, or None."""
            try:
                monitor = (self._target_monitor() or {}).get("monitor")
                return monitor.get_connector() if monitor else None
            except Exception:
                return None

        def _visibility_worker(self, generation, output):
            exposed = None
            try:
                overview = bool(self.ipc.is_overview_active())
                reply = jff_msg("workspaces")
                workspace = reply.get("workspace") if reply.get("ok") else None
                reply = jff_msg("status")
                if reply.get("ok"):
                    exposed = desktop_exposed(
                        overview, reply.get("windows", []), workspace, output
                    )
            except Exception as e:
                self.logger.debug(f"Desktop visibility check failed: {e}")
            self.schedule_in_gtk_thread(self._apply_exposure, exposed, generation)

        def _apply_exposure(self, exposed, generation):
            """``exposed`` is None when jff could not be asked: keep the state."""
            self._vis_busy = False
            if (
                exposed is not None
                and self._window is not None
                and generation == self._generation
                and exposed != self._exposed
            ):
                self._set_exposed(exposed)
            if self._vis_again:
                self._vis_again = False
                self._queue_visibility()

        def _set_exposed(self, exposed):
            if not exposed and self._renaming:
                # Never drop a name being typed; the recheck tries again.
                return
            self._exposed = exposed
            if not exposed:
                self._popover.popdown()
                self._set_selection(set())
                self._set_hover(None)
            self._window.set_visible(exposed)
            if exposed:
                self._window.present()
            self.logger.debug(f"Desktop {'shown' if exposed else 'hidden'}")

        def _follow_display(self):
            display = Gdk.Display.get_default()
            if display is None or self._display_handler:
                return
            self._display_monitors = display.get_monitors()
            self._display_handler = self._display_monitors.connect(
                "items-changed", self._on_monitors_changed
            )

        def _unfollow_display(self):
            if self._display_monitors is not None and self._display_handler:
                self._display_monitors.disconnect(self._display_handler)
            self._display_monitors = None
            self._display_handler = 0

        def _on_monitors_changed(self, *_):
            """Monitors came or went: put the desktop on the right one again."""
            if self._monitor_id:
                return
            self._monitor_id = self.glib.timeout_add(
                MONITOR_DELAY_MS, self._after_monitors_changed
            )

        def _after_monitors_changed(self):
            self._monitor_id = 0
            if self._window is not None:
                self._rebuild_window()
            return False

        def _on_resize(self, _area, width, height):
            if self._grid_size is None:
                self.logger.info(f"Desktop surface size: {width}x{height}")
            self._grid_size = (width, height)
            self._relayout()

        # ------------------------------------------------------------------
        # Scanning the desktop folder
        # ------------------------------------------------------------------

        def _watch(self, gfile):
            try:
                monitor = gfile.monitor_directory(Gio.FileMonitorFlags.NONE, None)
                monitor.connect("changed", lambda *_: self._refresh())
                self._monitors.append(monitor)
            except GLib.Error as e:
                self.logger.warning(f"Cannot watch {gfile.get_uri()}: {e.message}")

        def _refresh(self):
            """Rescan soon; a burst of file events makes one scan."""
            if self._scan_id or self._window is None:
                return
            self._scan_id = self.glib.timeout_add(SCAN_DELAY_MS, self._start_scan)

        def _start_scan(self):
            self._scan_id = 0
            if self._window is None:
                return False
            self._watch_folder_once()
            self.run_in_thread(self._scan_worker, dict(self._cfg), self._folder, self._generation)
            return False

        def _watch_folder_once(self):
            if self._monitors:
                return
            if os.path.isdir(self._folder):
                self._watch(Gio.File.new_for_path(self._folder))
            self._watch(Gio.File.new_for_uri("trash:///"))

        def _scan_worker(self, cfg, folder, generation):
            try:
                result = self._scan(cfg, folder)
            except Exception as e:
                self.logger.error(f"Desktop scan failed: {e}")
                return
            self.schedule_in_gtk_thread(self._apply_scan, result, generation)

        def _scan(self, cfg, folder):
            """``[(DesktopEntry, payload)]`` for everything on the desktop."""
            result = []
            home = os.path.expanduser("~")
            if cfg["show_home"]:
                result.append(
                    (
                        DesktopEntry(
                            key="system:home", name="Home", kind="system", rank=0
                        ),
                        {
                            "uri": Gio.File.new_for_path(home).get_uri(),
                            "path": home,
                            "icon_name": "user-home",
                        },
                    )
                )
            if cfg["show_trash"]:
                try:
                    info = Gio.File.new_for_uri("trash:///").query_info(
                        "trash::item-count", Gio.FileQueryInfoFlags.NONE, None
                    )
                    count = info.get_attribute_uint32("trash::item-count")
                except GLib.Error:
                    count = 0
                result.append(
                    (
                        DesktopEntry(
                            key="system:trash",
                            name="Recycle Bin",
                            kind="system",
                            rank=1,
                        ),
                        {
                            "uri": "trash:///",
                            "path": None,
                            "icon_name": "user-trash-full" if count else "user-trash",
                        },
                    )
                )

            if not os.path.isdir(folder):
                return result
            directory = Gio.File.new_for_path(folder)
            enumerator = directory.enumerate_children(
                FILE_ATTRIBUTES, Gio.FileQueryInfoFlags.NONE, None
            )
            while True:
                info = enumerator.next_file(None)
                if info is None:
                    break
                if not cfg["show_hidden"] and (
                    info.get_is_hidden() or info.get_is_backup()
                ):
                    continue
                name = info.get_name()
                path = os.path.join(folder, name)
                child = directory.get_child(name)
                is_dir = info.get_file_type() == Gio.FileType.DIRECTORY
                modified = info.get_modification_date_time()
                mtime = float(modified.to_unix()) if modified else 0.0
                payload = {
                    "uri": child.get_uri(),
                    "path": path,
                    "icon": info.get_icon(),
                }
                kind = "dir" if is_dir else "file"
                label = info.get_display_name() or name
                if not is_dir and name.endswith(".desktop"):
                    app = Gio.DesktopAppInfo.new_from_filename(path)
                    if app is not None:
                        if app.get_is_hidden():
                            continue
                        kind = "shortcut"
                        label = app.get_name() or label
                        payload["app"] = app
                        payload["icon"] = app.get_icon() or payload["icon"]
                thumb = info.get_attribute_byte_string("thumbnail::path")
                if thumb and not info.get_attribute_boolean("thumbnail::failed"):
                    payload["thumb"] = thumb
                result.append(
                    (
                        DesktopEntry(
                            key=payload["uri"],
                            name=label,
                            kind=kind,
                            size=0 if is_dir else info.get_size(),
                            mtime=mtime,
                            extension=""
                            if is_dir
                            else os.path.splitext(name)[1].casefold(),
                        ),
                        payload,
                    )
                )
            return result

        def _apply_scan(self, result, generation):
            if self._window is None or generation != self._generation:
                return
            self.logger.info(f"Desktop scan found {len(result)} icons in {self._folder}")
            self._entries = {entry.key: entry for entry, _ in result}
            self._payload = {entry.key: payload for entry, payload in result}

            stale = [key for key in self._positions if key not in self._entries]
            for key in stale:
                del self._positions[key]
            for key, cell in list(self._pending_cells.items()):
                if key in self._entries:
                    self._positions[key] = cell
                    del self._pending_cells[key]
            if stale:
                self._save_positions_soon()

            self._sync_widgets()
            self._relayout()
            self._refresh_cut_marks()
            self._start_pending_rename()

        # ------------------------------------------------------------------
        # Widgets and layout
        # ------------------------------------------------------------------

        def _sync_widgets(self, rebuild=False):
            if self._fixed is None:
                return
            icon = self._cfg["icon_size"]
            lines = self._cfg["label_lines"]
            cell_w, cell_h = cell_size(icon, lines)
            if rebuild:
                for item in self._widgets.values():
                    self._fixed.remove(item.box)
                self._widgets.clear()
            for key in [k for k in self._widgets if k not in self._entries]:
                self._fixed.remove(self._widgets.pop(key).box)
            for key, entry in self._entries.items():
                item = self._widgets.get(key)
                if item is None:
                    item = DesktopItem(icon, cell_w, cell_h, lines)
                    self._widgets[key] = item
                    self._fixed.put(item.box, 0, 0)
                    item.set_selected(key in self._selected)
                item.update(entry, self._payload[key])
            self._selected &= set(self._widgets)
            if self._anchor not in self._widgets:
                self._anchor = None
            if self._focus_key not in self._widgets:
                self._focus_key = None
            if self._hover not in self._widgets:
                self._hover = None

        def _saved_cells(self):
            cells = {}
            for key, value in self._positions.items():
                try:
                    cells[key] = (int(value[0]), int(value[1]))
                except (TypeError, ValueError, IndexError):
                    continue
            return cells

        def _relayout(self):
            if self._window is None or self._grid_size is None:
                return
            width, height = self._grid_size
            grid = make_grid(
                width,
                height,
                self._cfg["icon_size"],
                self._cfg["label_lines"],
                self._cfg["margin"],
            )
            self._grid = grid
            ordered = [
                e.key for e in sort_entries(self._entries.values(), self._cfg["sort_by"])
            ]
            cells, fresh = assign_cells(
                grid, ordered, self._saved_cells(), self._cfg["auto_arrange"]
            )
            for key in fresh:
                self._positions[key] = list(cells[key])
            if fresh:
                self._save_positions_soon()
            self._order = ordered
            self._cells = cells
            self._place_all()

        def _place_all(self):
            grid = self._grid
            if grid is None or self._fixed is None:
                return
            self._rects = {}
            for key, cell in self._cells.items():
                item = self._widgets.get(key)
                if item is None:
                    continue
                x, y = cell_origin(grid, cell)
                self._fixed.move(item.box, x, y)
                item.set_dragging(False)
                self._rects[key] = (x, y, grid.cell_w, grid.cell_h)
            if self._renaming:
                self._place_editor()

        def _item_at(self, x, y):
            if not self._icons_visible():
                return None
            for key in reversed(self._order):
                rect = self._rects.get(key)
                if rect and rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]:
                    return key
            return None

        def _set_selection(self, keys):
            keys = {k for k in keys if k in self._widgets}
            for key, item in self._widgets.items():
                item.set_selected(key in keys)
            self._selected = keys

        def _select_only(self, key):
            self._set_selection({key})
            self._anchor = key
            self._focus_key = key

        def _set_hover(self, key):
            if key == self._hover:
                return
            old = self._widgets.get(self._hover)
            if old:
                old.set_hover(False)
            new = self._widgets.get(key)
            if new:
                new.set_hover(True)
            self._hover = key

        def _refresh_cut_marks(self):
            for key, item in self._widgets.items():
                item.set_cut(self._payload.get(key, {}).get("path") in self._cut_paths)

        # ------------------------------------------------------------------
        # Pointer
        # ------------------------------------------------------------------

        def _modifiers(self, controller):
            state = controller.get_current_event_state()
            return (
                bool(state & Gdk.ModifierType.CONTROL_MASK),
                bool(state & Gdk.ModifierType.SHIFT_MASK),
            )

        def _in_editor(self, x, y):
            if not self._renaming or self._editor is None:
                return False
            rect = self._editor_rect(self._renaming)
            return bool(rect) and rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]

        def _on_motion(self, _controller, x, y):
            self._set_hover(self._item_at(x, y))

        def _on_leave(self, _controller):
            self._set_hover(None)

        def _on_drag_begin(self, gesture, x, y):
            self._drag_mode = "none"
            self._moved = False
            self._press = (x, y)
            if not self._icons_visible() or self._in_editor(x, y):
                return
            ctrl, shift = self._modifiers(gesture)
            key = self._item_at(x, y)
            if key:
                self._focus_key = key
                if ctrl:
                    self._set_selection(self._selected ^ {key})
                    self._anchor = key
                elif shift:
                    self._set_selection(range_between(self._order, self._anchor, key))
                else:
                    if key not in self._selected:
                        self._select_only(key)
                    self._drag_mode = "move"
                    self._press_key = key
            else:
                self._drag_mode = "band"
                self._band_base = set(self._selected) if ctrl else set()
                if not ctrl:
                    self._set_selection(set())
                    self._anchor = None

        def _on_drag_update(self, _gesture, dx, dy):
            if self._press is None:
                return
            if self._drag_mode == "move":
                if not self._moved and dx * dx + dy * dy < DRAG_THRESHOLD**2:
                    return
                if self._cfg["auto_arrange"] or self._grid is None:
                    return
                self._moved = True
                for key in self._selected:
                    cell = self._cells.get(key)
                    item = self._widgets.get(key)
                    if cell is None or item is None:
                        continue
                    x, y = cell_origin(self._grid, cell)
                    self._fixed.move(item.box, x + dx, y + dy)
                    item.set_dragging(True)
            elif self._drag_mode == "band":
                x0, y0 = self._press
                rect = normalize_rect(x0, y0, x0 + dx, y0 + dy)
                self._fixed.move(self._band, rect[0], rect[1])
                self._band.set_size_request(max(int(rect[2]), 1), max(int(rect[3]), 1))
                self._band.set_visible(True)
                hits = set(rubber_band_hits(self._rects, rect))
                selection = self._band_base | hits
                if selection != self._selected:
                    self._set_selection(selection)

        def _on_drag_end(self, _gesture, dx, dy):
            mode = self._drag_mode
            self._drag_mode = "none"
            if mode == "band":
                self._band.set_visible(False)
            elif mode == "move":
                if self._moved:
                    self._drop_selection(dx, dy)
                elif len(self._selected) > 1:
                    # A plain click on one of several selected items keeps just it.
                    self._select_only(self._press_key)
            self._moved = False
            self._press = None

        def _drop_selection(self, dx, dy):
            """Moves the selected icons by the cells the pointer travelled."""
            grid = self._grid
            if grid is None or self._press is None:
                return
            start = cell_at(grid, *self._press)
            end = cell_at(grid, self._press[0] + dx, self._press[1] + dy)
            delta = (end[0] - start[0], end[1] - start[1])
            moving = [k for k in self._order if k in self._selected]
            taken = {c for k, c in self._cells.items() if k not in self._selected}
            for key in moving:
                col, row = self._cells[key]
                target = (max(col + delta[0], 0), min(max(row + delta[1], 0), grid.rows - 1))
                cell = nearest_free_cell(grid, target, taken)
                taken.add(cell)
                self._cells[key] = cell
                self._positions[key] = list(cell)
            self._place_all()
            self._save_positions_soon()

        def _on_pressed(self, gesture, n_press, x, y):
            button = gesture.get_current_button()
            if self._in_editor(x, y):
                return
            if button == 1:
                self._overlay.grab_focus()
                if n_press == 2:
                    key = self._item_at(x, y)
                    if key:
                        self._open_key(key)
            elif button == 3:
                self._overlay.grab_focus()
                self._context_menu(x, y)

        def _on_drop(self, _target, value, x, y):
            """Files dragged in from a file manager are copied to the desktop."""
            try:
                files = value.get_files()
            except Exception:
                return False
            paths = [f.get_path() for f in files if f.get_path()]
            if not paths:
                return False
            cell = cell_at(self._grid, x, y) if self._grid else None
            self._transfer(paths, "copy", cell)
            return True

        # ------------------------------------------------------------------
        # Keyboard
        # ------------------------------------------------------------------

        def _on_key(self, _controller, keyval, _keycode, state):
            if self._renaming or self._window is None or not self._icons_visible():
                return False
            ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
            shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
            lower = Gdk.keyval_to_lower(keyval)

            if ctrl and lower == Gdk.KEY_a:
                self._set_selection(set(self._order))
                return True
            if ctrl and lower == Gdk.KEY_c:
                self._copy_selected(cut=False)
                return True
            if ctrl and lower == Gdk.KEY_x:
                self._copy_selected(cut=True)
                return True
            if ctrl and lower == Gdk.KEY_v:
                self._paste()
                return True
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self._open_selected()
                return True
            if keyval == Gdk.KEY_F2:
                self._rename_selected()
                return True
            if keyval == Gdk.KEY_Delete:
                self._delete_selected()
                return True
            if keyval == Gdk.KEY_F5:
                self._refresh()
                return True
            if keyval == Gdk.KEY_Escape:
                if self._selected:
                    self._set_selection(set())
                    return True
                return False
            direction = {
                Gdk.KEY_Left: "left",
                Gdk.KEY_Right: "right",
                Gdk.KEY_Up: "up",
                Gdk.KEY_Down: "down",
            }.get(keyval)
            if direction:
                self._move_focus(direction, shift)
                return True
            return False

        def _move_focus(self, direction, extend):
            if not self._order:
                return
            current = self._focus_key
            if current is None or current not in self._cells:
                self._select_only(self._order[0])
                return
            target = navigate(self._cells, current, direction)
            if target is None:
                return
            self._focus_key = target
            if extend:
                self._set_selection(self._selected | {target})
            else:
                self._set_selection({target})
                self._anchor = target

        # ------------------------------------------------------------------
        # Actions and menus
        # ------------------------------------------------------------------

        def _build_actions(self):
            group = Gio.SimpleActionGroup()

            def simple(name, callback):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda *_: callback())
                group.add_action(action)

            simple("open", self._open_selected)
            simple("cut", lambda: self._copy_selected(cut=True))
            simple("copy", lambda: self._copy_selected(cut=False))
            simple("paste", self._paste)
            simple("delete", self._delete_selected)
            simple("rename", self._rename_selected)
            simple("refresh", self._refresh)
            simple("new-folder", lambda: self._new_item("folder"))
            simple("new-text", lambda: self._new_item("text"))
            simple("open-terminal", self._open_terminal)
            simple("empty-trash", self._confirm_empty_trash)

            def radio(name, value, callback):
                action = Gio.SimpleAction.new_stateful(
                    name, GLib.VariantType.new("s"), GLib.Variant.new_string(value)
                )
                action.connect("change-state", callback)
                group.add_action(action)

            def toggle(name, value, callback):
                action = Gio.SimpleAction.new_stateful(
                    name, None, GLib.Variant.new_boolean(value)
                )
                action.connect("change-state", callback)
                group.add_action(action)

            radio("view", view_name_for_size(self._cfg["icon_size"]), self._on_view)
            radio("sort", self._cfg["sort_by"], self._on_sort)
            toggle("auto-arrange", self._cfg["auto_arrange"], self._on_auto_arrange)
            toggle("show-icons", self._cfg["show_icons"], self._on_show_icons)

            self._overlay.insert_action_group("desktop", group)
            self._actions = group

        def _sync_action_states(self):
            group = self._actions
            if group is None:
                return
            group.lookup_action("view").set_state(
                GLib.Variant.new_string(view_name_for_size(self._cfg["icon_size"]))
            )
            group.lookup_action("sort").set_state(
                GLib.Variant.new_string(self._cfg["sort_by"])
            )
            group.lookup_action("auto-arrange").set_state(
                GLib.Variant.new_boolean(self._cfg["auto_arrange"])
            )
            group.lookup_action("show-icons").set_state(
                GLib.Variant.new_boolean(self._cfg["show_icons"])
            )

        def _on_view(self, action, value):
            size = VIEW_SIZES.get(value.get_string())
            if size:
                action.set_state(value)
                self._update_setting("icon_size", size, rebuild=True)

        def _on_sort(self, action, value):
            name = value.get_string()
            if name in SORT_KEYS:
                action.set_state(value)
                # Choosing an order lays every icon out again in that order.
                self._positions.clear()
                self._update_setting("sort_by", name)

        def _on_auto_arrange(self, action, value):
            action.set_state(value)
            self._update_setting("auto_arrange", value.get_boolean())

        def _on_show_icons(self, action, value):
            action.set_state(value)
            self._update_setting("show_icons", value.get_boolean())

        def _desktop_menu(self):
            menu = Gio.Menu()

            view = Gio.Menu()
            view.append("Large icons", "desktop.view::large")
            view.append("Medium icons", "desktop.view::medium")
            view.append("Small icons", "desktop.view::small")
            toggles = Gio.Menu()
            toggles.append("Auto arrange icons", "desktop.auto-arrange")
            toggles.append("Show desktop icons", "desktop.show-icons")
            view.append_section(None, toggles)
            menu.append_submenu("View", view)

            sort = Gio.Menu()
            sort.append("Name", "desktop.sort::name")
            sort.append("Size", "desktop.sort::size")
            sort.append("Item type", "desktop.sort::type")
            sort.append("Date modified", "desktop.sort::modified")
            menu.append_submenu("Sort by", sort)
            menu.append("Refresh", "desktop.refresh")

            edit = Gio.Menu()
            edit.append("Paste", "desktop.paste")
            menu.append_section(None, edit)

            new = Gio.Menu()
            new.append("Folder", "desktop.new-folder")
            new.append("Text Document", "desktop.new-text")
            create = Gio.Menu()
            create.append_submenu("New", new)
            menu.append_section(None, create)

            if self._terminal_command():
                tools = Gio.Menu()
                tools.append("Open in Terminal", "desktop.open-terminal")
                menu.append_section(None, tools)
            return menu

        def _item_menu(self):
            menu = Gio.Menu()
            menu.append("Open", "desktop.open")
            entries = self._selected_entries()
            if any(e.key == "system:trash" for e in entries):
                menu.append("Empty Recycle Bin", "desktop.empty-trash")
            files = [e for e in entries if e.kind != "system"]
            if files:
                clipboard = Gio.Menu()
                clipboard.append("Cut", "desktop.cut")
                clipboard.append("Copy", "desktop.copy")
                menu.append_section(None, clipboard)
                manage = Gio.Menu()
                manage.append("Delete", "desktop.delete")
                if len(entries) == 1 and files[0].kind in ("dir", "file"):
                    manage.append("Rename", "desktop.rename")
                menu.append_section(None, manage)
            return menu

        def _context_menu(self, x, y):
            key = self._item_at(x, y)
            if key:
                if key not in self._selected:
                    self._select_only(key)
                model = self._item_menu()
            else:
                self._set_selection(set())
                self._menu_cell = cell_at(self._grid, x, y) if self._grid else None
                model = self._desktop_menu()
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
            self._popover.set_menu_model(model)
            self._popover.set_pointing_to(rect)
            self._popover.popup()

        def _on_menu_closed(self, *_):
            if self._overlay is not None and not self._renaming:
                self._overlay.grab_focus()

        # ------------------------------------------------------------------
        # Opening, deleting, clipboard
        # ------------------------------------------------------------------

        def _selected_entries(self):
            return [self._entries[k] for k in self._order if k in self._selected]

        def _open_selected(self):
            for key in [k for k in self._order if k in self._selected]:
                self._open_key(key)

        def _open_key(self, key):
            payload = self._payload.get(key)
            if not payload:
                return
            try:
                app = payload.get("app")
                if app is not None:
                    app.launch([], None)
                else:
                    Gio.AppInfo.launch_default_for_uri(payload["uri"], None)
            except GLib.Error as e:
                self.logger.error(f"Cannot open {key}: {e.message}")
                self._notify("Cannot open the item.")

        def _notify(self, message):
            self.notify_send("Desktop", message, "dialog-error")

        def _selected_files(self):
            return [
                Gio.File.new_for_uri(e.key)
                for e in self._selected_entries()
                if e.kind != "system"
            ]

        def _delete_selected(self):
            files = self._selected_files()
            if files:
                self.run_in_thread(self._trash_files, files)

        def _trash_files(self, files):
            failed = []
            for gfile in files:
                try:
                    gfile.trash(None)
                except GLib.Error as e:
                    self.logger.error(f"Cannot trash {gfile.get_uri()}: {e.message}")
                    failed.append(gfile.get_basename())
            if failed:
                self.schedule_in_gtk_thread(
                    self._notify, f"Could not move to the trash: {', '.join(failed)}"
                )
            self.schedule_in_gtk_thread(self._refresh)

        def _copy_selected(self, cut):
            files = self._selected_files()
            if not files or self._window is None:
                return
            try:
                provider = Gdk.ContentProvider.new_typed(
                    Gdk.FileList, Gdk.FileList.new_from_list(files)
                )
                self._window.get_clipboard().set_content(provider)
            except Exception as e:
                self.logger.error(f"Cannot fill the clipboard: {e}")
                return
            self._cut_paths = {f.get_path() for f in files if f.get_path()} if cut else set()
            self._refresh_cut_marks()

        def _paste(self):
            if self._window is None:
                return
            self._window.get_clipboard().read_value_async(
                Gdk.FileList, GLib.PRIORITY_DEFAULT, None, self._on_clipboard_files
            )

        def _on_clipboard_files(self, clipboard, result):
            try:
                value = clipboard.read_value_finish(result)
                files = value.get_files() if value else []
            except GLib.Error:
                return
            paths = [f.get_path() for f in files if f.get_path()]
            if not paths:
                return
            moving = bool(self._cut_paths) and set(paths) <= self._cut_paths
            if moving:
                self._cut_paths = set()
                try:
                    clipboard.set_content(None)
                except Exception:
                    pass
                self._refresh_cut_marks()
            self._transfer(paths, "move" if moving else "copy", self._menu_cell)

        def _transfer(self, paths, mode, cell):
            argv = transfer_command(mode, paths, self._folder)
            if not argv:
                return
            if cell is not None:
                self._pre_place(paths, cell)
            self.run_in_thread(self._run_transfer, argv)

        def _run_transfer(self, argv):
            try:
                os.makedirs(self._folder, exist_ok=True)
                done = subprocess.run(argv, capture_output=True, text=True, check=False)
                if done.returncode != 0:
                    self.logger.error(f"{argv[0]} failed: {done.stderr.strip()}")
                    self.schedule_in_gtk_thread(self._notify, "Could not copy the items.")
            except OSError as e:
                self.logger.error(f"Transfer failed: {e}")
            self.schedule_in_gtk_thread(self._refresh)

        def _pre_place(self, paths, cell):
            """Remembers where the items that are about to arrive should land."""
            grid = self._grid
            if grid is None:
                return
            taken = set(self._cells.values())
            for path in paths:
                target = os.path.join(self._folder, os.path.basename(path))
                key = Gio.File.new_for_path(target).get_uri()
                placed = nearest_free_cell(grid, cell, taken)
                taken.add(placed)
                self._pending_cells[key] = list(placed)

        # ------------------------------------------------------------------
        # New items and rename
        # ------------------------------------------------------------------

        def _new_item(self, kind):
            try:
                taken = set(os.listdir(self._folder))
            except OSError:
                taken = set()
            if kind == "folder":
                name = unique_name("New folder", taken)
            else:
                name = unique_name("New Text Document", taken, ".txt")
            path = os.path.join(self._folder, name)
            key = Gio.File.new_for_path(path).get_uri()
            self._pending_rename = key
            if self._menu_cell is not None:
                self._pre_place([path], self._menu_cell)
            self.run_in_thread(self._create_item, kind, path)

        def _create_item(self, kind, path):
            try:
                os.makedirs(self._folder, exist_ok=True)
                if kind == "folder":
                    os.mkdir(path)
                else:
                    with open(path, "x", encoding="utf-8"):
                        pass
            except OSError as e:
                self.logger.error(f"Cannot create {path}: {e}")
                self._pending_rename = None
                self.schedule_in_gtk_thread(self._notify, "Could not create the item.")
            self.schedule_in_gtk_thread(self._refresh)

        def _later(self, delay, callback, *args):
            def run():
                callback(*args)
                return False

            self.glib.timeout_add(delay, run)

        def _start_pending_rename(self):
            key = self._pending_rename
            if key and key in self._widgets:
                self._pending_rename = None
                self._select_only(key)
                self._later(80, self._begin_rename, key)

        def _rename_selected(self):
            entries = self._selected_entries()
            if len(entries) == 1 and entries[0].kind in ("dir", "file"):
                # A short delay lets a closing menu give the focus back first.
                self._later(60, self._begin_rename, entries[0].key)

        def _editor_rect(self, key):
            rect = self._rects.get(key)
            if not rect or self._grid is None:
                return None
            x, y, w, _h = rect
            top = y + CELL_TOP_PAD + self._cfg["icon_size"] + CELL_GAP
            return (x + 4, top, w - 8, 26)

        def _place_editor(self):
            rect = self._editor_rect(self._renaming) if self._renaming else None
            if rect and self._editor is not None:
                self._fixed.move(self._editor, rect[0], rect[1])

        def _begin_rename(self, key):
            entry = self._entries.get(key)
            item = self._widgets.get(key)
            if self._renaming or entry is None or item is None:
                return
            rect = self._editor_rect(key)
            if rect is None:
                return
            editor = Gtk.Entry()
            editor.add_css_class("desktop-item-editor")
            editor.set_text(entry.name)
            editor.set_alignment(0.5)
            editor.set_size_request(int(rect[2]), -1)
            editor.connect("activate", lambda *_: self._finish_rename(True))

            keys = Gtk.EventControllerKey.new()
            keys.connect("key-pressed", self._on_editor_key)
            editor.add_controller(keys)
            focus = Gtk.EventControllerFocus.new()
            focus.connect("leave", lambda *_: self._finish_rename(True))
            editor.add_controller(focus)

            self._renaming = key
            self._editor = editor
            item.label.set_opacity(0)
            self._fixed.put(editor, rect[0], rect[1])
            stem, _ext = split_rename(entry.name, entry.kind == "dir")

            def focus_editor():
                editor.grab_focus()
                editor.select_region(0, len(stem))
                return False

            self.glib.idle_add(focus_editor)

        def _on_editor_key(self, _controller, keyval, _keycode, _state):
            if keyval == Gdk.KEY_Escape:
                self._finish_rename(False)
                return True
            return False

        def _finish_rename(self, commit):
            key = self._renaming
            if not key:
                return
            # Cleared first: removing the editor makes it lose focus, which
            # would call this again.
            self._renaming = None
            editor, self._editor = self._editor, None
            text = editor.get_text().strip() if editor is not None else ""
            item = self._widgets.get(key)
            if editor is not None and self._fixed is not None:
                self._fixed.remove(editor)
            if item is not None:
                item.label.set_opacity(1)
            if self._overlay is not None:
                self._overlay.grab_focus()
            entry = self._entries.get(key)
            if not commit or entry is None or not text or text == entry.name:
                return
            try:
                existing = set(os.listdir(self._folder))
            except OSError:
                existing = set()
            error = validate_new_name(text, entry.name, existing)
            if error:
                self._notify(error)
                return
            self.run_in_thread(self._rename_file, key, text)

        def _rename_file(self, key, new_name):
            try:
                renamed = Gio.File.new_for_uri(key).set_display_name(new_name, None)
            except GLib.Error as e:
                self.logger.error(f"Cannot rename {key}: {e.message}")
                self.schedule_in_gtk_thread(self._notify, "Could not rename the item.")
                return
            self.schedule_in_gtk_thread(self._after_rename, key, renamed.get_uri())

        def _after_rename(self, old_key, new_key):
            cell = self._positions.pop(old_key, None)
            if cell is not None:
                self._positions[new_key] = cell
                self._save_positions_soon()
            self._refresh()

        # ------------------------------------------------------------------
        # Trash and terminal
        # ------------------------------------------------------------------

        def _confirm_empty_trash(self):
            try:
                dialog = Gtk.AlertDialog()
                dialog.set_message("Empty the Recycle Bin?")
                dialog.set_detail("Every item in it will be deleted permanently.")
                dialog.set_buttons(["Cancel", "Empty Recycle Bin"])
                dialog.set_cancel_button(0)
                dialog.set_default_button(0)
                dialog.choose(self._window, None, self._on_trash_choice)
            except Exception as e:
                # Never delete for good without asking.
                self.logger.error(f"Cannot ask to empty the trash: {e}")

        def _on_trash_choice(self, dialog, result):
            try:
                choice = dialog.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                self.run_in_thread(self._empty_trash)

        def _delete_tree(self, gfile):
            try:
                kind = gfile.query_file_type(Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
                if kind == Gio.FileType.DIRECTORY:
                    children = gfile.enumerate_children(
                        "standard::name", Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None
                    )
                    while True:
                        info = children.next_file(None)
                        if info is None:
                            break
                        self._delete_tree(gfile.get_child(info.get_name()))
                gfile.delete(None)
            except GLib.Error as e:
                self.logger.error(f"Cannot delete {gfile.get_uri()}: {e.message}")

        def _empty_trash(self):
            trash = Gio.File.new_for_uri("trash:///")
            try:
                children = trash.enumerate_children(
                    "standard::name", Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None
                )
                while True:
                    info = children.next_file(None)
                    if info is None:
                        break
                    self._delete_tree(trash.get_child(info.get_name()))
            except GLib.Error as e:
                self.logger.error(f"Cannot empty the trash: {e.message}")
            self.schedule_in_gtk_thread(self._refresh)

        def _terminal_command(self):
            configured = self._cfg["terminal"].strip()
            if configured:
                return configured
            for name in TERMINALS:
                if shutil.which(name):
                    return name
            return None

        def _open_terminal(self):
            command = self._terminal_command()
            if not command:
                return
            folder = self._folder if os.path.isdir(self._folder) else os.path.expanduser("~")

            def spawn():
                try:
                    subprocess.Popen(shlex.split(command), cwd=folder, start_new_session=True)
                except (OSError, ValueError) as e:
                    self.logger.error(f"Cannot start {command}: {e}")

            self.run_in_thread(spawn)

        # ------------------------------------------------------------------
        # Saved icon positions
        # ------------------------------------------------------------------

        def _positions_path(self):
            return self.get_data_path("desktop", "positions.json")

        def _load_positions(self):
            try:
                with open(self._positions_path(), "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                return
            cells = data.get("cells") if isinstance(data, dict) else None
            if not isinstance(cells, dict):
                return
            for key, value in cells.items():
                try:
                    self._positions[str(key)] = [int(value[0]), int(value[1])]
                except (TypeError, ValueError, IndexError):
                    continue

        def _save_positions_soon(self):
            if self._save_id:
                return
            self._save_id = self.glib.timeout_add(SAVE_DELAY_MS, self._save_positions_tick)

        def _save_positions_tick(self):
            self._save_id = 0
            self._save_positions()
            return False

        def _save_positions(self):
            path = self._positions_path()
            tmp = f"{path}.tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "cells": self._positions}, f)
                os.replace(tmp, path)
            except OSError as e:
                self.logger.error(f"Cannot save the icon positions: {e}")

    return DesktopPlugin
