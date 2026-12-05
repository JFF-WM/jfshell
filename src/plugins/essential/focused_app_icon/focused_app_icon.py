def get_plugin_metadata(panel):
    about = (
        "Shows the name of the focused app in the top panel, right after the "
        "Overview button and before the global menu."
    )

    id = "org.jfshell.plugin.focused_app_icon"
    default_container = "top-panel-left"
    container, id = panel.config_handler.get_plugin_container(default_container, id)

    return {
        "id": id,
        "name": "Focused App Name",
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
    from typing import Any, Optional

    from src.plugins.core._base import BasePlugin

    class FocusedAppIconPlugin(BasePlugin):
        """
        Name of the focused window's app: its app id, with ``-`` as spaces.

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
        TOP_OFFSET = 4

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.box: Any = None
            self.label: Any = None
            self._subscribed: list = []
            self._generation = 0
            self._refresh_source = 0
            self._shown_app_id = ""
            try:
                chars = int(
                    float(
                        self.get_plugin_setting_add_hint(
                            ["max_name_chars"],
                            40,
                            "Longest app name shown, in characters; longer ones end in '...'.",
                        )
                    )
                )
            except (TypeError, ValueError):
                chars = 40
            self.max_name_chars = max(chars, 4)

        # ---------------------------------------------------------- lifecycle
        def on_start(self) -> None:
            label = self.gtk.Label()
            label.add_css_class("focused-app-name")
            label.set_valign(self.gtk.Align.CENTER)
            label.set_xalign(0.0)

            box = self.gtk.Box(orientation=self.gtk.Orientation.HORIZONTAL)
            box.add_css_class("focused-app")
            box.set_valign(self.gtk.Align.CENTER)
            box.set_margin_start(6)
            box.set_margin_end(6)
            # The buttons next to this box get padding-top 5px / padding-bottom 1px
            # from top-panel.css (panel-fit-keep), which seats their content 2px below
            # the middle. A margin of twice that moves the centered box down by 2px.
            box.set_margin_top(self.TOP_OFFSET)
            box.append(label)
            # Nothing is shown until a window has focus: no empty gap in the panel.
            box.set_visible(False)
            box.connect("map", self._center_in_panel)
            self.box = box
            self.label = label
            self.main_widget = (box, "append")

            try:
                self.plugins["css_generator"].install_css("focused_app_icon.css")
            except Exception as e:
                self.logger.error(f"focused_app_icon: could not install CSS: {e}")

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
            """GTK thread: shows the app name of ``window`` or hides the widget."""
            if generation != self._generation or self.box is None:
                return False

            app_id = self._clean_app_id(window)
            if not app_id:
                self._shown_app_id = ""
                self.box.set_visible(False)
                return False
            if app_id == self._shown_app_id:
                return False
            self._shown_app_id = app_id
            self.label.set_text(self._shorten(self._app_name(app_id)))
            self.box.set_visible(True)
            return False

        def _center_in_panel(self, box: Any) -> None:
            """
            The loader puts every plugin in a FlowBox aligned to the top edge, which
            pins content shorter than the panel to the top. Center that box instead
            so the name lines up with the Overview button and the menu text.
            """
            flow = box.get_ancestor(self.gtk.FlowBox)
            if flow is not None:
                flow.set_valign(self.gtk.Align.CENTER)

        # --------------------------------------------------------------- name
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
        def _app_name(app_id: str) -> str:
            """The shown name: the app id with ``-`` as spaces."""
            return app_id.replace("-", " ")

        def _shorten(self, name: str) -> str:
            """
            Cut a name longer than ``max_name_chars``. Done on the text, not with
            Pango ellipsizing: an ellipsized label can be squeezed below its text
            whenever the panel is short of room.
            """
            if len(name) <= self.max_name_chars:
                return name
            return name[: self.max_name_chars - 1].rstrip() + "\u2026"

    return FocusedAppIconPlugin
