def get_plugin_metadata(panel):
    from src.core.panel_mode import is_single_mode

    about = (
        "Adds a Show Desktop button to the single panel. It toggles jff's "
        "show-desktop: the first click minimizes every window, the second one "
        "restores them."
    )

    id = "org.jfshell.plugin.show_desktop"
    default_container = "single-panel-buttons"
    container, id = panel.config_handler.get_plugin_container(default_container, id)
    if not is_single_mode(panel):
        # Only the single panel has the button. Not stored, so the configured
        # container is back when the mode is.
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
    from src.core.panel_mode import is_single_mode
    from src.plugins.core._base import BasePlugin

    class ShowDesktopPlugin(BasePlugin):
        """A button that calls jff's ``show-desktop`` toggle.

        jff does the work (minimize every shown window, restore them in their
        old stacking order), so the button only sends the command. The socket
        call blocks, so it runs on a worker thread.
        """

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.button = None
            self._single = is_single_mode(panel_instance)
            self.add_hint(["Configuration for the Show Desktop button."], None)
            self.icon_name = self.get_plugin_setting_add_hint(
                ["icon"],
                "user-desktop-symbolic",
                "Icon name of the button that toggles show desktop.",
            )

        def on_start(self):
            if not self._single:
                return
            icon = self.gtk_helper.icon_exist(
                str(self.icon_name),
                [
                    "video-display-symbolic",
                    "view-restore-symbolic",
                    "go-down-symbolic",
                ],
            )
            self.button = self.gtk.Button.new_from_icon_name(icon)
            self.button.set_tooltip_text("Show desktop")
            self.button.add_css_class("show-desktop-button")
            self.button.add_css_class("flat")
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
