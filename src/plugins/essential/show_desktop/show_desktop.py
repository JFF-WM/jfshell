from src.shared.i18n import tr




def get_plugin_metadata(panel):
    from src.core.panel_mode import is_single_mode

    about = (
        "Adds a thin Show Desktop strip at the right end of the single panel. "
        "It toggles jff's show-desktop: the first click minimizes every "
        "window, the second one restores them."
    )

    id = "org.jfshell.plugin.show_desktop"
    # Own slot at the far right edge. Not stored, so a container configured for
    # the classic layout is untouched.
    container = "single-panel-show-desktop"
    if not is_single_mode(panel):
        # Only the single panel has the button.
        container = "background"

    return {
        "id": id,
        "name": "Show Desktop",
        "version": "1.0.0",
        "enabled": True,
        "container": container,
        "index": 1,
        "priority": 100,
        "deps": ["css_generator"],
        "description": about,
    }


def get_plugin_class():
    from src.core.panel_mode import is_single_mode, single_edge_strip_height
    from src.plugins.core._base import BasePlugin

    class ShowDesktopPlugin(BasePlugin):
        """Thin edge button that sends jff's ``show-desktop`` toggle from a worker thread."""

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.button = None
            self._single = is_single_mode(panel_instance)
            self._strip_height = single_edge_strip_height(panel_instance.config_handler)

        def on_start(self):
            if not self._single:
                return
            self.button = self.gtk.Button()
            self.button.set_tooltip_text(tr("Show desktop"))
            self.button.add_css_class("show-desktop-button")
            # The loader wraps the widget in a start aligned FlowBox, which would
            # shrink an empty button to a dash, so the height is explicit.
            self.button.set_size_request(-1, self._strip_height)
            self.button.connect("clicked", self._on_clicked)
            self.gtk_helper.add_cursor_effect(self.button)
            self.main_widget = (self.button, "append")

        def _on_clicked(self, _button):
            self.run_in_thread(self._toggle)

        def _toggle(self):
            try:
                if self.ipc.toggle_show_desktop() is None:
                    self.logger.warning("jff did not toggle show-desktop.")
            except Exception as e:
                self.logger.error(f"Show desktop toggle failed: {e}")

    return ShowDesktopPlugin
