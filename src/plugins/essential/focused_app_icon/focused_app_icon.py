def get_plugin_metadata(panel):
    about = (
        "Shows the icon of the focused app in the top panel, right after the "
        "Overview button and before the global menu."
    )

    id = "org.jfshell.plugin.focused_app_icon"
    default_container = "top-panel-left"
    container, id = panel.config_handler.get_plugin_container(default_container, id)

    return {
        "id": id,
        "name": "Focused App Icon",
        "version": "1.0.0",
        "enabled": True,
        "container": container,
        # The loader appends widgets in (priority desc, index) order: the Overview
        # button is 990 and the global menu 0, so 980 lands between them.
        "index": 2,
        "priority": 980,
        "deps": ["css_generator", "overview", "event_manager"],
        "description": about,
    }


def get_plugin_class():
    import os
    from typing import Any, Dict, Optional, Tuple

    from gi.repository import Gio
    from src.plugins.core._base import BasePlugin

    class FocusedAppIconPlugin(BasePlugin):
        """
        Icon of the focused window's app.

        Flow: focus related events from the event manager only schedule a short
        debounced refresh. The refresh asks jff for the focused window on a worker
        thread (the socket call blocks) and the result is applied on the GTK thread.
        A generation counter drops answers that were overtaken by a newer refresh.
        """

        NAME = "focused_app_icon"
        EVENTS = (
            "view-focused",
            "view-mapped",
            "view-unmapped",
            "view-app-id-changed",
        )
        REFRESH_DELAY_MS = 50
        FALLBACK_ICON = "application-x-executable"
        TOP_OFFSET = 4

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.image: Any = None
            self._subscribed: list = []
            self._generation = 0
            self._refresh_source = 0
            self._shown_key: Optional[Tuple[str, str]] = None
            # (app_id, brought icon) -> (icon name or file path, display name)
            self._icon_cache: Dict[Tuple[str, str], Tuple[str, str]] = {}
            try:
                size = int(
                    float(
                        self.get_plugin_setting_add_hint(
                            ["icon_size"],
                            18,
                            "Pixel size of the focused app icon in the panel.",
                        )
                    )
                )
            except (TypeError, ValueError):
                size = 18
            self.icon_size = max(size, 8)

        # ---------------------------------------------------------- lifecycle
        def on_start(self) -> None:
            image = self.gtk.Image()
            image.add_css_class("focused-app-icon")
            image.set_pixel_size(self.icon_size)
            image.set_valign(self.gtk.Align.CENTER)
            image.set_margin_start(6)
            image.set_margin_end(6)
            # The buttons next to this icon get padding-top 5px / padding-bottom 1px
            # from top-panel.css (panel-fit-keep), which seats their content 2px below
            # the middle. A margin of twice that moves the centered icon down by 2px.
            image.set_margin_top(self.TOP_OFFSET)
            # Nothing is shown until a window has focus: no empty gap in the panel.
            image.set_visible(False)
            image.connect("map", self._center_in_panel)
            self.image = image
            self.main_widget = (image, "append")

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
        def _handle_event(self, _msg: dict) -> None:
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
                self.logger.error(f"focused_app_icon: focused window query failed: {e}")
                window = None
            self.schedule_in_gtk_thread(self._apply_window, generation, window)

        # ----------------------------------------------------------- applying
        def _apply_window(self, generation: int, window: Optional[dict]) -> bool:
            """GTK thread: shows the icon of ``window`` or hides the widget."""
            if generation != self._generation or self.image is None:
                return False

            app_id = self._clean_app_id(window)
            brought = self._brought_icon(window)
            if not app_id and not brought:
                self._shown_key = None
                self.image.set_visible(False)
                return False

            key = (app_id, brought)
            if key == self._shown_key:
                return False
            self._shown_key = key

            icon, name = self._resolve(app_id, brought)
            self._set_icon(icon)
            self.image.set_tooltip_text(name or None)
            self.image.set_visible(True)
            return False

        def _center_in_panel(self, image: Any) -> None:
            """
            The loader puts every plugin in a FlowBox aligned to the top edge, which
            pins an icon shorter than the panel to the top. Center that box instead
            so the icon lines up with the Overview button and the menu text.
            """
            flow = image.get_ancestor(self.gtk.FlowBox)
            if flow is not None:
                flow.set_valign(self.gtk.Align.CENTER)

        def _set_icon(self, icon: str) -> None:
            if os.path.isabs(icon) and os.path.isfile(icon):
                self.image.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(icon)))
            else:
                self.image.set_from_icon_name(icon)
            self.image.set_pixel_size(self.icon_size)

        # --------------------------------------------------------- resolution
        @staticmethod
        def _clean_app_id(window: Optional[dict]) -> str:
            """The window's app id, or ``""`` (jff reports a missing one as "nil")."""
            if not window:
                return ""
            app_id = window.get("app_id")
            if not isinstance(app_id, str) or app_id in ("", "nil"):
                return ""
            return app_id

        @staticmethod
        def _brought_icon(window: Optional[dict]) -> str:
            """
            The icon the client gave its window (``{"name", "path"}``), or ``""``.
            A path to a file that exists comes before a theme icon name.
            """
            icon = window.get("icon") if window else None
            if not isinstance(icon, dict):
                return ""
            path = icon.get("path")
            if isinstance(path, str) and os.path.isabs(path) and os.path.isfile(path):
                return path
            name = icon.get("name")
            if isinstance(name, str) and name.strip():
                return name
            return ""

        @staticmethod
        def _gicon_to_str(gicon: Any) -> str:
            if isinstance(gicon, Gio.ThemedIcon):
                names = gicon.get_names()
                return names[0] if names else ""
            if isinstance(gicon, Gio.FileIcon):
                return gicon.get_file().get_path() or ""
            return ""

        @staticmethod
        def _desktop_info(app_id: str) -> Any:
            for candidate in dict.fromkeys((app_id, app_id.lower())):
                info = Gio.DesktopAppInfo.new(f"{candidate}.desktop")
                if info is not None:
                    return info
            return None

        def _resolve(self, app_id: str, brought: str) -> Tuple[str, str]:
            """
            Icon (theme name or absolute file path) and display name of an app.
            Order: its desktop entry (what the user installed), the icon its window
            brought, then a theme lookup by app id.
            """
            cache_key = (app_id, brought)
            cached = self._icon_cache.get(cache_key)
            if cached:
                return cached

            icon = ""
            name = app_id
            info = self._desktop_info(app_id) if app_id else None
            if info is not None:
                icon = self._gicon_to_str(info.get_icon())
                name = info.get_display_name() or app_id
            if not icon:
                icon = brought
            if not icon and app_id:
                icon = self.gtk_helper.icon_exist(app_id)
                if icon == "image-missing":
                    icon = ""
            result = (icon or self.FALLBACK_ICON, name)
            self._icon_cache[cache_key] = result
            return result

    return FocusedAppIconPlugin
