def get_plugin_metadata(panel):
    about = (
        "Shows the icon and title of the focused window in the panel, right after "
        "the Overview button and before the global menu."
    )

    id = "org.jfshell.plugin.window_title"
    default_container = "top-panel-left"
    container, id = panel.config_handler.get_plugin_container(default_container, id)
    from src.core.panel_mode import is_single_mode

    if is_single_mode(panel) and not _live_spot_is_off(panel):
        # The live spot has that place. Not stored, so turning it off, or going back
        # to the classic mode, gives the title its container back.
        container = "background"

    return {
        "id": id,
        "name": "Window Title",
        "version": "1.1.0",
        "enabled": True,
        "container": container,
        # The loader appends widgets in (priority desc, index) order: the Overview
        # button is 990 and the global menu 0, so 980 lands between them.
        "index": 2,
        "priority": 980,
        "deps": ["css_generator", "overview", "event_manager"],
        "description": about,
    }


def _live_spot_is_off(panel) -> bool:
    disabled = panel.config_handler.get_root_setting(["plugins", "disabled"], []) or []
    return "live_spot" in disabled


def get_plugin_class():
    import os
    from typing import Any, Optional

    from src.core.panel_mode import is_quiet_style, is_single_mode
    from src.plugins.core._base import BasePlugin
    from src.plugins.essential.dock_taskbar._model import (
        find_desktop,
        is_generic_app_id,
        window_icon,
    )
    from ._text import clean_app_id, fade_steps, shorten, shown_text

    class WindowTitlePlugin(BasePlugin):
        """
        Icon and title of the focused window.

        Flow: window events from the event manager only schedule a short debounced
        refresh. The refresh asks jff for the focused window on a worker thread (the
        socket call blocks) and the result is applied on the GTK thread. A generation
        counter drops answers that were overtaken by a newer refresh.
        """

        NAME = "window_title"
        TITLE_EVENT = "view-title-changed"
        EVENTS = (
            "view-focused",
            "view-mapped",
            "view-unmapped",
            "view-app-id-changed",
            TITLE_EVENT,
        )
        REFRESH_DELAY_MS = 50
        TOP_OFFSET = 4

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.box: Any = None
            self.label: Any = None
            self.icon: Any = None
            self._subscribed: list = []
            self._generation = 0
            self._refresh_source = 0
            self._window_id: Any = None
            self._shown: Any = None
            # app id -> its desktop entry; the entries are read again for a new app
            self._entries: list = []
            self._records: dict = {}
            self.text_mode = self.setting(["text"])
            self.show_icon = bool(self.setting(["show_icon"]))
            self.icon_size = int(self.setting(["icon_size"]))
            self.max_chars = int(self.setting(["max_name_chars"]))
            self.quiet = is_quiet_style(panel_instance.config_handler)

        # ---------------------------------------------------------- lifecycle
        def on_start(self) -> None:
            if is_single_mode(self._panel_instance) and not _live_spot_is_off(
                self._panel_instance
            ):
                return
            label = self.gtk.Label()
            label.add_css_class("window-title-text")
            label.set_valign(self.gtk.Align.CENTER)
            label.set_xalign(0.0)

            icon = self.gtk.Image()
            icon.set_pixel_size(self.icon_size)
            icon.set_valign(self.gtk.Align.CENTER)
            icon.set_visible(self.show_icon)

            box = self.gtk.Box(orientation=self.gtk.Orientation.HORIZONTAL, spacing=8)
            box.add_css_class("window-title")
            box.set_valign(self.gtk.Align.CENTER)
            box.set_margin_start(6)
            box.set_margin_end(6)
            if not is_single_mode(self._panel_instance):
                # The buttons next to this box get padding-top 5px / padding-bottom 1px
                # from top-panel.css (panel-fit-keep), which seats their content 2px
                # below the middle. A margin of twice that moves the box down by 2px.
                box.set_margin_top(self.TOP_OFFSET)
            box.append(icon)
            box.append(label)
            # Nothing is shown until a window has focus: no empty gap in the panel.
            box.set_visible(False)
            box.connect("map", self._center_in_panel)
            self.box = box
            self.label = label
            self.icon = icon
            self.main_widget = (box, "append")

            try:
                self.plugins["css_generator"].install_css("window_title.css")
            except Exception as e:
                self.logger.error(f"window_title: could not install CSS: {e}")

            manager = self.plugins.get("event_manager")
            if manager:
                for event in self.EVENTS:
                    manager.subscribe_to_event(event, self._handle_event, self.NAME)
                    self._subscribed.append(event)
            self._schedule_refresh()

        def on_stop(self) -> None:
            self._generation += 1
            if self._refresh_source:
                self.glib.source_remove(self._refresh_source)
                self._refresh_source = 0
            manager = self.plugins.get("event_manager")
            if manager:
                for event in self._subscribed:
                    manager.unsubscribe_from_event(event, self._handle_event)
            self._subscribed = []

        # ------------------------------------------------------------- events
        def _handle_event(self, msg: dict) -> None:
            if msg.get("event") == self.TITLE_EVENT:
                # Terminals retitle themselves all the time, also unfocused ones.
                if (msg.get("view") or {}).get("id") != self._window_id:
                    return
            self._schedule_refresh()

        def _schedule_refresh(self) -> None:
            if self._refresh_source:
                return
            self._refresh_source = self.glib.timeout_add(
                self.REFRESH_DELAY_MS, self._refresh
            )

        def _refresh(self) -> bool:
            self._refresh_source = 0
            self._generation += 1
            self.run_in_thread(self._fetch_focused, self._generation)
            return False

        def _fetch_focused(self, generation: int) -> None:
            """Worker thread: asks jff for the focused window."""
            try:
                window = self.ipc.get_focused_window()
            except Exception as e:
                self.logger.error(f"window_title: focused window query failed: {e}")
                window = None
            self.schedule_in_gtk_thread(self._apply_window, generation, window)

        # ----------------------------------------------------------- applying
        def _apply_window(self, generation: int, window: Optional[dict]) -> bool:
            """GTK thread: shows the icon and text of ``window`` or hides the widget."""
            if generation != self._generation or self.box is None:
                return False

            window = window or {}
            self._window_id = window.get("id")
            app_id = clean_app_id(window)
            title = window.get("title") or ""
            record = self._desktop_entry(app_id, title) or {}
            text = shown_text(self.text_mode, title, record.get("name", ""), app_id)
            if not text:
                self._shown = None
                self.box.set_visible(False)
                return False
            icon = self._icon_for(window, app_id, record) if self.show_icon else ""
            if (text, icon) == self._shown:
                return False
            self._shown = (text, icon)
            self._set_text(text)
            self.box.set_tooltip_text(text if len(text) > self.max_chars else None)
            self._set_icon(icon)
            self.box.set_visible(True)
            return False

        def _set_text(self, text: str) -> None:
            """A title too long ends in "…", or fades out in the quiet look."""
            if not self.quiet:
                self.label.set_text(shorten(text, self.max_chars))
                return
            text, steps = fade_steps(text, self.max_chars)
            attrs = self.pango.AttrList()
            for start, end, opacity in steps:
                attr = self.pango.attr_foreground_alpha_new(int(opacity * 65535))
                attr.start_index, attr.end_index = start, end
                attrs.insert(attr)
            self.label.set_text(text)
            self.label.set_attributes(attrs)

        def _center_in_panel(self, box: Any) -> None:
            """
            The loader puts every plugin in a FlowBox aligned to the top edge, which
            pins content shorter than the panel to the top. Center that box instead
            so the title lines up with the Overview button and the menu text.
            """
            flow = box.get_ancestor(self.gtk.FlowBox)
            if flow is not None:
                flow.set_valign(self.gtk.Align.CENTER)

        # ---------------------------------------------------------- app, icon
        def _desktop_entry(self, app_id: str, title: str) -> Optional[dict]:
            """The desktop entry of an app, matched the way the dock does it."""
            if not app_id:
                return None
            if app_id not in self._records:
                self._entries = self._read_desktop_entries()
                self._records[app_id] = find_desktop(self._entries, app_id)
            if self._records[app_id] is None and is_generic_app_id(app_id):
                # A Wine or Proton game: only the title tells which one.
                return find_desktop(self._entries, app_id, (title,))
            return self._records[app_id]

        def _read_desktop_entries(self) -> list:
            return [
                {
                    "id": (info.get_id() or "").removesuffix(".desktop"),
                    "wm_class": info.get_startup_wm_class() or "",
                    "name": info.get_display_name() or "",
                    "icon": self._icon_name(info.get_icon()),
                }
                for info in self.gio.AppInfo.get_all()
                if isinstance(info, self.gio.DesktopAppInfo)
            ]

        def _icon_name(self, gicon: Any) -> str:
            """Theme icon name or file path of a Gio icon, or ``""``."""
            if isinstance(gicon, self.gio.FileIcon):
                return gicon.get_file().get_path() or ""
            if isinstance(gicon, self.gio.ThemedIcon):
                return next(iter(gicon.get_names()), "")
            return ""

        def _icon_for(self, window: dict, app_id: str, record: dict) -> str:
            """The same icon the dock shows: desktop entry, theme, then the window's own."""
            if record.get("icon"):
                return record["icon"]
            theme = self.gtk.IconTheme.get_for_display(self.box.get_display())
            for name in (app_id, app_id.lower()):
                if name and theme.has_icon(name):
                    return name
            return window_icon([window]) or (
                self.gtk_helper.icon_exist(app_id) if app_id else ""
            )

        def _set_icon(self, icon: str) -> None:
            self.icon.set_visible(bool(icon))
            if os.path.isabs(icon):
                self.icon.set_from_gicon(
                    self.gio.FileIcon.new(self.gio.File.new_for_path(icon))
                )
            elif icon:
                self.icon.set_from_icon_name(icon)

    return WindowTitlePlugin
