from src.shared.i18n import tr




def get_plugin_metadata(panel_instance):
    """Retrieves metadata for the Dock Taskbar plugin."""
    plugin_id = "org.jfshell.plugin.dock_taskbar"
    position = str(
        panel_instance.config_handler.get_root_setting(
            [plugin_id, "panel", "position"], "bottom"
        )
    ).lower()
    containers = {
        "top": "top-panel-center",
        "bottom": "bottom-panel-center",
    }
    from src.core.panel_mode import is_single_mode

    container = containers.get(position, "bottom-panel-center")
    if is_single_mode(panel_instance):
        # Launchers and running apps sit in the middle of the panel.
        container = "single-panel-center"
    return {
        "id": plugin_id,
        "name": "Dock Taskbar",
        "version": "1.0.0",
        "enabled": True,
        "container": container,
        "deps": ["event_manager", "css_generator", "app_launcher"],
        "description": (
            "Dock and taskbar in one: pinned launchers plus running apps, always "
            "grouped per application, with window thumbnails on hover."
        ),
    }


def get_plugin_class():
    from src.plugins.core._base import BasePlugin
    from ._audio import DockTaskbarAudio
    from ._config import DockTaskbarConfig
    from ._events import DockTaskbarEvents
    from ._menu import DockTaskbarMenu
    from ._model import (
        BOX,
        SEPARATOR,
        Entry,
        any_audio,
        apply_drop,
        build_entries,
        command_from_cmdline,
        command_name,
        key_variants,
        strip_field_codes,
        view_app_id,
        find_desktop,
        group_boxes,
        opened_box,
        is_generic_app_id,
        window_icon,
        with_hidden,
        with_pinned,
        without,
    )
    from ._preview import DockTaskbarPreview
    from ._region import DockTaskbarRegion
    from ._ui import DockBar, DockTaskbarUI

    # The launcher list of the old dockbar, used until this plugin saves its own.
    DOCKBAR_ID = "org.jfshell.plugin.dockbar"

    class DockTaskbarPlugin(BasePlugin):
        """One bar for pinned launchers and running windows.

        Every application is a single icon, whether it is pinned, running or
        both. Its windows are reached by hovering the icon (thumbnails), by
        clicking (focus, or cycle when the app is already focused) or by
        scrolling over it.
        """

        # Wait before a burst of compositor events is turned into one sync.
        SYNC_DELAY_MS = 60
        # Wait before a burst of PulseAudio events is turned into one refresh.
        AUDIO_DELAY_MS = 150

        def __init__(self, panel_instance):
            super().__init__(panel_instance)

        def on_start(self):
            # entry key -> Entry of the last sync (only apps, no separators)
            self.entry_map = {}
            # Every entry of the last sync, separators included, in bar order.
            self.entries = []
            # entry key -> widget (button or separator)
            self.widgets = {}
            # Keys of the unpinned groups, so they keep their place.
            self.order = []
            # entry key -> id of the window focused last in that group
            self.last_focused = {}
            # container id -> tab order and front window (see group_boxes)
            self.box_memory = {}
            # Id of the container whose capsule is unfolded.
            self.open_box = None
            self._app_infos = {}
            # Every desktop entry (see desktop_records) and the matches found.
            self._desktop_records = None
            self._desktop_matches = {}
            self._sync_id = 0
            self._audio_id = 0
            self._config_monitor = None
            self._last_config_mtime = 0.0
            # output -> DockBar of the copies of the panel on the other monitors
            self.mirror_bars = {}
            self._mirror_host = None
            self.launcher_icon = "start-here"

            self.config = DockTaskbarConfig(self)
            self.config.register_settings()
            self.position = self.config.panel_position
            self.audio = DockTaskbarAudio()

            self.ui = DockTaskbarUI(self)
            self.menu = DockTaskbarMenu(self)
            self.preview = DockTaskbarPreview(self)
            self.events = DockTaskbarEvents(self)
            self.region = DockTaskbarRegion(self)

            self.ui.create_layout()
            self.ui.attach_launcher()
            self.sync()
            self.main_widget = (self.dock, "append")
            self.events.subscribe()
            if self.config.show_audio_indicator:
                self.audio.start_watch(lambda: self.glib.idle_add(self._audio_changed))
            self.watch_config()
            self.plugins["css_generator"].install_css("dock_taskbar.css")
            self.plugins["css_generator"].add_mode_listener(self._on_mode)
            self._setup_exclusive_zone()
            if self.config.blur_to_dock:
                self.region.start()
            self._setup_mirrors()

        # --- one bar per monitor ---

        def all_bars(self):
            """The bar of the main panel window, then the copies on other monitors.

            Each has ``dock``, ``widgets``, ``launcher_button`` and ``region``.
            """
            return [self, *self.mirror_bars.values()]

        def _on_mode(self, mode):
            """Dark or light was turned on: the launcher may have an icon for each."""
            launcher = self.plugins.get("app_launcher")
            if launcher is None:
                return
            self.launcher_icon = launcher.icon_for(mode)
            for bar in self.all_bars():
                self.ui.show_launcher_icon(bar, self.launcher_icon)

        def all_widgets(self):
            """Every icon button and separator of every bar."""
            return [w for bar in self.all_bars() for w in bar.widgets.values()]

        def _setup_mirrors(self):
            """Asks the bottom panel for a window on every other monitor."""
            if self.position != "bottom" or not self.config.all_monitors:
                return
            host = self.plugins.get("bottom_panel")
            if host is None or not hasattr(host, "set_mirroring"):
                self.logger.warning(
                    "Dock taskbar: the bottom panel cannot be shown on every monitor."
                )
                return
            self._mirror_host = host
            host.add_mirror_listener(self._on_mirror)
            host.set_mirroring(True)

        def _teardown_mirrors(self):
            host = self._mirror_host
            if host is None:
                return
            host.remove_mirror_listener(self._on_mirror)
            for output in list(self.mirror_bars):
                self._remove_mirror(output)
            host.set_mirroring(False)
            self._mirror_host = None

        def _on_mirror(self, kind, output, box):
            """A window for another monitor came (``added``) or goes (``removed``)."""
            if kind == "added":
                self._add_mirror(output, box)
            elif kind == "removed":
                self._remove_mirror(output)

        def _add_mirror(self, output, box):
            bar = DockBar(output)
            self.ui.create_layout(bar)
            self.ui.attach_launcher(bar)
            bar.region = DockTaskbarRegion(self, lambda: bar.dock)
            box.append(bar.dock)
            self.mirror_bars[output] = bar
            self.events.add_bar(output, bar)
            if self.config.blur_to_dock:
                bar.region.start()
            self.sync()

        def _remove_mirror(self, output):
            bar = self.mirror_bars.pop(output, None)
            if bar is None:
                return
            self.events.remove_bar(output)
            bar.region.stop()
            self._park_launcher()
            self.ui.clear(bar)

        def open_launcher(self, button):
            """Opens (or closes) the app launcher popover from the button of a copy.

            The popover has one parent, the launcher's own button. For the time it
            is open it sits on ``button``, then it goes back.
            """
            launcher = self.plugins.get("app_launcher")
            ensure = getattr(launcher, "ensure_popover_launcher", None)
            if ensure is not None:
                ensure()
            popover = getattr(launcher, "popover_launcher", None)
            if popover is None:
                return
            if popover.is_visible():
                popover.popdown()
                return
            if popover.get_parent() is not button:
                popover.unparent()
                popover.set_parent(button)
            handler = 0

            def closed(*_):
                popover.disconnect(handler)
                self.glib.idle_add(self._park_launcher)

            handler = popover.connect("closed", closed)
            popover.popup()

        def _park_launcher(self):
            """Puts the launcher popover back on the launcher's own button."""
            launcher = self.plugins.get("app_launcher")
            popover = getattr(launcher, "popover_launcher", None)
            home = getattr(launcher, "appmenu", None)
            if popover is not None and home is not None:
                if popover.get_parent() is not home:
                    popover.unparent()
                    popover.set_parent(home)
            return False

        def _setup_exclusive_zone(self):
            if not self.config.layer_always_exclusive:
                return
            window = self.panel_for_container(self.get_plugin_metadata()["container"])
            if window:
                self.layer_shell.set_layer(window, self.layer_shell.Layer.TOP)
                self.layer_shell.auto_exclusive_zone_enable(window)

        # --- pinned launchers (config) ---

        def load_pinned(self):
            """The pinned launchers: ``[{"id", "cmd", "icon", "app_id"?}, ...]``.

            Same shape as the dockbar plugin keeps, so its list is picked up
            until this plugin saves one of its own.
            """
            pid = str(self.plugin_id)
            items = self.config_handler.get_root_setting([pid, "app"], None)
            if items is None:
                items = self.config_handler.get_root_setting([DOCKBAR_ID, "app"], [])
            if isinstance(items, dict):
                items = [
                    {**data, "id": data.get("id", name)}
                    for name, data in items.items()
                    if isinstance(data, dict)
                ]
            return [i for i in (items or []) if isinstance(i, dict)]

        def save_pinned(self, items):
            """Stores the launcher list and redraws the bar."""
            self.config_handler.set_root_setting([str(self.plugin_id), "app"], items)
            self.sync()

        def _pin_item(self, entry):
            """The launcher config for a running app, or None without a command."""
            if entry.kind == BOX:
                return None
            cmd = self.command_for(entry)
            if not cmd:
                return None
            info = self.app_info(entry.app_id)
            return {
                "id": info["name"] or entry.app_id,
                "cmd": cmd,
                "icon": self.icon_for(entry),
                "app_id": entry.app_id,
            }

        def pin(self, entry):
            """Adds a running app to the launchers."""
            item = self._pin_item(entry)
            if item is not None:
                self.save_pinned(with_pinned(self.load_pinned(), item))

        def unpin(self, entry):
            if entry.pinned:
                self.save_pinned(without(self.load_pinned(), entry.index))

        def set_hidden(self, entry, hidden):
            """Moves a launcher into the revealer (or back to the bar).

            While its app has windows the launcher stays on the bar, see
            ``Entry.stashed``.
            """
            if entry.pinned:
                self.save_pinned(with_hidden(self.load_pinned(), entry.index, hidden))

        def move_entry(self, source_key, target_key, after):
            """An icon was dragged next to another one: reorder (and maybe pin).

            Launchers are reordered in the config; the other apps only change
            their place on the bar. An unpinned app dropped among the launchers
            gets pinned there. Runs from an idle callback, so it returns False.
            """
            pinned = self.load_pinned()
            new_pinned, new_order = apply_drop(
                pinned,
                self.order,
                self.entries,
                source_key,
                target_key,
                after,
                self._pin_item,
            )
            self.order = new_order
            if new_pinned != pinned:
                self.save_pinned(new_pinned)
            else:
                self.sync()
            return False

        def watch_config(self):
            """Redraws the bar when the config file is edited by hand."""
            try:
                config_file = self.config_handler.config_file
                gfile = self.gio.File.new_for_path(str(config_file))
                self._config_monitor = gfile.monitor_file(
                    self.gio.FileMonitorFlags.NONE, None
                )
                self._config_monitor.connect("changed", self._on_config_file_changed)
                self._last_config_mtime = self.os.path.getmtime(config_file)
            except Exception as e:
                self.logger.error(f"Dock taskbar config watcher failed: {e}")

        def _on_config_file_changed(self, monitor, file, other_file, event_type):
            Event = self.gio.FileMonitorEvent
            if event_type not in (
                Event.CHANGES_DONE_HINT,
                Event.MOVED,
                Event.CHANGED,
            ):
                return
            try:
                mtime = self.os.path.getmtime(self.config_handler.config_file)
            except OSError:
                return
            if mtime > self._last_config_mtime + 0.1:
                self._last_config_mtime = mtime
                self.glib.idle_add(self._reload_pinned)

        def _reload_pinned(self):
            self.config_handler.reload_config()
            self.sync()
            return False

        # --- syncing ---

        def is_valid_view(self, view: dict) -> bool:
            """Whether a window dict from the IPC belongs on the bar."""
            return bool(
                view
                and view.get("id") is not None
                and (view.get("app_id") or view.get("app-id")) not in ("nil", "", None)
            )

        def schedule_sync(self):
            """Syncs soon; a burst of events makes one sync."""
            if not self._sync_id:
                self._sync_id = self.glib.timeout_add(
                    self.SYNC_DELAY_MS, self._sync_timeout
                )

        def _sync_timeout(self):
            self._sync_id = 0
            self.sync()
            return False

        def schedule_audio(self):
            """Refreshes the speaker badges soon; a burst of events makes one."""
            if not self._audio_id:
                self._audio_id = self.glib.timeout_add(
                    self.AUDIO_DELAY_MS, self._audio_timeout
                )

        def _audio_changed(self):
            """Runs on the GTK loop when PulseAudio reported a change."""
            self.schedule_audio()
            return False

        def _audio_timeout(self):
            self._audio_id = 0
            self.refresh_audio()
            return False

        def refresh_audio(self):
            """Marks the icons of the apps that play sound (or play it muted)."""
            flags = {}
            tab_flags = {}
            if self.config.show_audio_indicator:
                boxed = [e for e in self.entry_map.values() if e.kind == BOX]
                pids = {v.get("pid") for e in boxed for v in e.views}
                if boxed:
                    # By window: a browser can have one window in a container and
                    # another outside, both of the same process.
                    tab_flags = self.audio.view_flags(
                        [v for e in self.entry_map.values() for v in e.views]
                    )
                flags = self.audio.flags(
                    {
                        key: [v.get("pid") for v in entry.views]
                        for key, entry in self.entry_map.items()
                        if entry.kind != BOX
                    }
                )
                for key, entry in self.entry_map.items():
                    if entry.kind != BOX and any(
                        v.get("pid") in pids for v in entry.views
                    ):
                        flags[key] = any_audio(entry.views, tab_flags)
            for bar in self.all_bars():
                for key, widget in bar.widgets.items():
                    entry = self.entry_map.get(key)
                    if entry is None:
                        continue
                    if entry.kind == BOX:
                        self.ui.capsules.set_audio(widget, tab_flags)
                    else:
                        self.ui.set_audio(widget, *flags.get(key, (False, False)))
            if self.preview.is_visible():
                self.preview.refresh_audio()

        def sync(self):
            """Rebuilds the entries from the windows and the launchers, and redraws."""
            if self._sync_id:
                self.glib.source_remove(self._sync_id)
                self._sync_id = 0
            try:
                views = [v for v in self.ipc.list_windows() if self.is_valid_view(v)]
            except Exception as e:
                self.logger.error(f"Dock taskbar could not list windows: {e}")
                return
            extra = {}
            for view in views:
                app_id = view_app_id(view)
                if app_id not in extra:
                    extra[app_id] = self.app_info(app_id)["keys"]
            entries, self.order = build_entries(
                self.load_pinned(),
                views,
                self.order,
                self.config.show_unpinned,
                extra,
                self._boxes(views),
            )
            self.entries = entries
            self.entry_map = {e.key: e for e in entries if e.kind != SEPARATOR}
            for entry in self.entry_map.values():
                own = entry.views if entry.kind == BOX else entry.views + entry.contained
                focused = next((v for v in own if v.get("is_focused")), None)
                if focused is not None:
                    self.last_focused[entry.key] = focused.get("id")
            for bar in self.all_bars():
                self.ui.apply(entries, bar)
                bar.region.request()
            self.refresh_audio()
            open_key = self.preview.key
            if open_key in self.entry_map:
                self.preview.refresh_if_changed(
                    open_key, self.entry_map[open_key].views
                )

        def _boxes(self, views):
            """The containers to show as capsules (see group_boxes)."""
            if not self.config.group_containers:
                return []
            self.open_box = opened_box(views, self.open_box)
            if not any(v.get("container") for v in views):
                self.box_memory.clear()
                return []
            try:
                reported = self.ipc.list_containers()
            except Exception as e:
                self.logger.debug(f"Dock taskbar could not list containers: {e}")
                reported = []
            return group_boxes(views, reported, self.box_memory, self.open_box)

        # --- facts about an entry ---

        def app_info(self, app_id):
            """Desktop-entry facts for an app id: extra match keys, name and command."""
            cached = self._app_infos.get(app_id)
            if cached is not None:
                return cached
            info = {"keys": set(), "name": "", "cmd": ""}
            desktop = None
            if app_id:
                try:
                    for candidate in dict.fromkeys((app_id, app_id.lower())):
                        desktop = self.gio.DesktopAppInfo.new(f"{candidate}.desktop")
                        if desktop:
                            break
                except Exception as e:
                    self.logger.debug(f"Desktop entry lookup failed for {app_id}: {e}")
                    desktop = None
            if desktop:
                commandline = desktop.get_commandline() or ""
                info["name"] = desktop.get_display_name() or ""
                info["cmd"] = strip_field_codes(commandline)
                info["keys"] = key_variants(command_name(commandline)) | key_variants(
                    desktop.get_startup_wm_class()
                )
            self._app_infos[app_id] = info
            return info

        def command_for(self, entry):
            """The command that starts a new instance of the entry's app, or ''."""
            if entry.pinned:
                cmd = str(entry.item.get("cmd") or "").strip()
                if cmd:
                    return cmd
            cmd = self.app_info(entry.app_id)["cmd"]
            return cmd or self._process_command(entry)

        def _process_command(self, entry):
            """The command of a running window's process, for apps with no desktop entry."""
            for view in entry.views:
                pid = view.get("pid")
                if not isinstance(pid, int) or pid <= 0:
                    continue
                try:
                    with open(f"/proc/{pid}/cmdline", "rb") as handle:
                        raw = handle.read()
                except OSError:
                    continue
                cmd = command_from_cmdline(raw)
                if cmd:
                    return cmd
            return ""

        def icon_for(self, entry):
            """Icon name (or absolute file path) of an entry."""
            if entry.pinned and entry.item.get("icon"):
                return str(entry.item["icon"])
            # The desktop entry comes first: it is what the user installed or wrote.
            record = self.desktop_for(entry)
            if record and record["icon"]:
                return record["icon"]
            if entry.app_id and self._theme_has_icon(entry.app_id):
                return self.gtk_helper.icon_exist(entry.app_id)
            # Nothing installed for this app (a game run through Wine or Proton,
            # say): the icon its window brought is better than the closest name
            # the fuzzy search can find.
            brought = window_icon(entry.views)
            if brought:
                return brought
            if entry.app_id:
                return self.gtk_helper.icon_exist(entry.app_id)
            return "application-x-executable"

        def desktop_records(self):
            """Every installed desktop entry as ``{"id", "wm_class", "name", "icon"}``."""
            if self._desktop_records is None:
                self._desktop_records = self._read_desktop_records()
                self._watch_desktop_entries()
            return self._desktop_records

        def _read_desktop_records(self):
            records = []
            for info in self.gio.AppInfo.get_all():
                if not isinstance(info, self.gio.DesktopAppInfo):
                    continue
                records.append(
                    {
                        "id": (info.get_id() or "").removesuffix(".desktop"),
                        "wm_class": info.get_startup_wm_class() or "",
                        "name": info.get_display_name() or "",
                        "icon": self._icon_of(info.get_icon()),
                    }
                )
            return records

        def _icon_of(self, gicon):
            """Theme icon name or absolute file path of a Gio icon, or ''."""
            if isinstance(gicon, self.gio.FileIcon):
                return gicon.get_file().get_path() or ""
            if isinstance(gicon, self.gio.ThemedIcon):
                names = gicon.get_names()
                return names[0] if names else ""
            return ""

        def _watch_desktop_entries(self):
            """Forgets the desktop entries when an application is installed or removed."""
            if getattr(self, "_apps_monitor", None) is not None:
                return
            try:
                self._apps_monitor = self.gio.AppInfoMonitor.get()
                self._apps_monitor.connect("changed", self._on_apps_changed)
            except Exception as e:
                self.logger.debug(f"Could not watch the desktop entries: {e}")

        def _on_apps_changed(self, *_args):
            self._desktop_records = None
            self._desktop_matches = {}

        def desktop_for(self, entry):
            """The desktop entry of an entry's app, or None (see find_desktop)."""
            if not entry.app_id:
                return None
            titles = (
                tuple(v.get("title") or "" for v in entry.views)
                if is_generic_app_id(entry.app_id)
                else ()
            )
            cache_key = (entry.app_id, titles)
            if cache_key not in self._desktop_matches:
                self._desktop_matches[cache_key] = find_desktop(
                    self.desktop_records(), entry.app_id, titles
                )
            return self._desktop_matches[cache_key]

        def _theme_has_icon(self, app_id):
            """Whether the icon theme has an icon named like the app id."""
            from gi.repository import Gdk, Gtk

            theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
            return any(
                theme.has_icon(name) for name in dict.fromkeys((app_id, app_id.lower()))
            )

        def name_for(self, entry):
            """Name shown in the tooltip (the bar itself shows no titles)."""
            if entry.kind == BOX:
                return entry.name or tr("Container")
            if entry.pinned and entry.item.get("id"):
                return str(entry.item["id"])
            return self.app_info(entry.app_id)["name"] or entry.app_id

        # --- actions ---

        def activate(self, key):
            """Click on an icon: launch, focus the group, or cycle through it."""
            entry = self.entry_map.get(key)
            if entry is None:
                return
            if not entry.running and entry.contained:
                # Open, but only inside a container: go there.
                self.focus_view(self._last_focused_view(entry, entry.contained))
            elif not entry.running:
                self.launch(entry)
            elif entry.kind == BOX:
                self.focus_view(entry.front_view)
            elif len(entry.views) > 1 and entry.focused and self.config.cycle_on_click:
                self.cycle(key, 1)
            else:
                self.focus_view(self._last_focused_view(entry))

        def _last_focused_view(self, entry, views=None):
            views = views or entry.views
            focused = next((v for v in views if v.get("is_focused")), None)
            if focused is not None:
                return focused
            last = self.last_focused.get(entry.key)
            return next((v for v in views if v.get("id") == last), views[0])

        def cycle(self, key, direction):
            """Focuses the next (1) or previous (-1) window of a group.

            Returns True when there was a group of several windows to cycle.
            """
            entry = self.entry_map.get(key)
            if entry is None or len(entry.views) < 2:
                return False
            views = entry.views
            current = next(
                (i for i, v in enumerate(views) if v.get("is_focused")), None
            )
            if current is None and entry.kind == BOX:
                current = views.index(entry.front_view)
            if current is None:
                target = views[0] if direction > 0 else views[-1]
            else:
                target = views[(current + direction) % len(views)]
            self.focus_view(target)
            return True

        def launch(self, entry):
            """Starts a new instance of the entry's app."""
            cmd = "" if entry.kind == BOX else self.command_for(entry)
            if cmd:
                self.cmd.run(cmd)
                # An app opened from the revealer closes it again.
                if entry.stashed:
                    self.ui.close_stash()

        def focus_view(self, view):
            """Focuses one window through the jff IPC."""
            vid = view.get("id")
            if vid is None:
                return
            try:
                self.ipc.close_overview()
                self.ipc.set_focus(vid)
            except Exception as e:
                self.logger.error(f"Focus failed for ID {vid}: {e}")

        def close_view(self, view):
            """Asks one window to close (the app may still ask to save)."""
            vid = view.get("id")
            if vid is None:
                return
            try:
                self.ipc.close_window(vid)
            except Exception as e:
                self.logger.error(f"Close failed for ID {vid}: {e}")

        def window_name(self, view):
            """Name of the app of a window."""
            app_id = view_app_id(view)
            return self.app_info(app_id)["name"] or app_id

        def window_icon(self, view):
            """Icon of a window that is not looked at as part of an entry."""
            return self.icon_for(Entry(key="", app_id=view_app_id(view), views=[view]))

        def capture(self, view):
            """A picture of one window; jff saves it and says so itself."""

            def work():
                error = self.ipc.capture_window(view["id"])
                self.schedule_in_gtk_thread(self.told, error)

            self.run_in_thread(work)

        def told(self, error):
            """Shows why jff did not do something. ``error`` is empty when it did."""
            if error:
                self.notify_send(tr("Dock"), error, "dialog-warning-symbolic")

        def close_all(self, entry):
            for view in list(entry.views):
                self.close_view(view)

        # --- lifecycle ---

        def on_disable(self):
            if "css_generator" in self.plugins:
                self.plugins["css_generator"].remove_mode_listener(self._on_mode)
            if self._sync_id:
                self.glib.source_remove(self._sync_id)
                self._sync_id = 0
            if self._audio_id:
                self.glib.source_remove(self._audio_id)
                self._audio_id = 0
            self.audio.stop_watch()
            self.audio.close()
            self.ui.remove_badge_css()
            if self._config_monitor:
                self._config_monitor.cancel()
                self._config_monitor = None
            self.events.unsubscribe()
            self.region.stop()
            self._teardown_mirrors()
            self.preview.destroy()
            self.menu.destroy()

    return DockTaskbarPlugin
