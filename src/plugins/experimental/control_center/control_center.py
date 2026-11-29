def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.control_center",
        "name": "ControlCenter",
        "version": "1.0.0",
        "enabled": True,
        "priority": 99,
        "deps": ["css_generator"],
        "description": "Plugin Control Center for JFShell",
    }


def get_plugin_class():
    import gi
    from typing import Dict, Any

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gtk, Adw, Gdk  # pyright: ignore
    from src.plugins.core._base import BasePlugin
    from ._helpers import ControlCenterHelpers
    from ._ui import get_ui_class
    from ._logic import get_logic_class

    class ControlCenter(BasePlugin):
        """
        The main Control Center window bridge.
        Delegates UI construction to ui.py and business logic to logic.py.
        """

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            # do_activate can be reached (e.g. from the app launcher) before the
            # delayed start has run, so the state it reads must exist from here on.
            self.win = None
            self._initialized = False
            self._css_installed = False

        def _initialize(self):
            """Builds the UI/logic objects once; safe to call from any entry point."""
            if self._initialized:
                return
            self._initialized = True
            self.config = {}
            self.widget_map = {}
            self.ui_key_to_plugin_id_map: Dict[str, str] = {}

            # Module instances
            self.helper = ControlCenterHelpers(self)
            self.ui = get_ui_class()(self)
            self.logic = get_logic_class()(self)

            # Attributes populated by UI class
            self.win = None
            self.toast_overlay: Adw.ToastOverlay = None  # pyright: ignore
            self.split_view = None
            self.sidebar_list = None
            self.content_page = None
            self.content_title = None
            self.content_stack = None
            self.banner = None
            self.search_bar = None
            self.search_entry = None
            # ui key -> sidebar row, and the text a search is matched against
            self.category_rows = {}
            self.search_index = {}
            # Categories with edits that are not saved yet
            self.dirty = set()
            self._populating = False

            # CSS Provider stored here for UI access
            self.current_wp_css_provider = None

            self.gtk = Gtk
            self.adw = Adw

        def _install_css(self):
            """Registers the stylesheet once css_generator is available."""
            css_generator = self.plugins.get("css_generator")
            if css_generator and not self._css_installed:
                css_generator.install_css("control-center.css")
                self._css_installed = True

        def delay_on_start(self):
            self._initialize()
            self._install_css()
            return False

        def on_start(self):
            self.glib.timeout_add_seconds(3, self.delay_on_start)

        def load_config(self):
            """Syncs configuration state."""
            self.config = self.config_handler.config_data

        def do_activate(self):
            """Initializes and presents the Control Center window."""
            self._initialize()
            self._install_css()
            if not self.win:
                self.win = self.ui.create_window()
                self.win.connect("close-request", self.on_close_request)

                self.load_config()
                # Delegated to logic.py
                self.logic.setup_categories()

            self.win.present()

        def create_content_page(
            self, category_name: str, data: Dict[str, Any]
        ) -> Adw.PreferencesPage:
            """Bridge to Logic content generation."""
            return self.logic.create_content_page(category_name, data)

        def on_row_selected(self, listbox, row):
            """Opens the page of the category picked in the sidebar."""
            if row is None or self._populating:
                return
            self.logic.show_category(row.ui_key)

        def on_search_changed(self, search_entry):
            """Bridge to search filtering logic."""
            self.logic.on_search_changed(search_entry)

        def mark_dirty(self, category_name: str):
            """Remembers that a category has edits that are not saved yet."""
            self.dirty.add(category_name)
            if self.banner is not None:
                self.banner.set_revealed(True)

        def save_dirty(self):
            """Saves the edited categories."""
            self.helper.save_dirty()

        def _on_add_field_clicked(self, row, group, category_name):
            """Bridge to dynamic field logic."""
            self.helper._on_add_field_clicked(row, group, category_name)  # pyright: ignore

        def _on_plugin_enable_toggled(self, switch, gparam, category_name):
            """Bridge to plugin runtime management logic."""
            self.logic._on_plugin_enable_toggled(switch, gparam, category_name)

        def on_close_request(self, window):
            """Asks what to do with unsaved edits before the window closes."""
            if not self.dirty:
                self._destroy_window()
                return True

            dialog = self.helper.make_dialog(
                "Save Changes?",
                "Some settings have changed and are not saved yet.",
            )
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("discard", "Discard")
            dialog.add_response("save", "Save")
            dialog.set_response_appearance(
                "discard", Adw.ResponseAppearance.DESTRUCTIVE
            )
            dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("save")
            dialog.set_close_response("cancel")

            def on_response(_dialog, response):
                if response == "save":
                    self.save_dirty()
                    if self.dirty:  # saving failed: keep the window and the edits
                        return
                elif response != "discard":
                    return
                self._destroy_window()

            dialog.connect("response", on_response)
            dialog._present()
            return True

        def _destroy_window(self):
            """Cleans up window reference on close."""
            self.dirty.clear()
            if self.win is not None:
                self.win.destroy()
            self.win = None

        def get_icon_for_category(self, category_name: str) -> str:
            """Logic for icon resolution."""
            if category_name == "theme":
                return "preferences-desktop-appearance-symbolic"
            norm_name = category_name.replace("_", " ").split()[0].lower()
            icon_theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())  # pyright: ignore

            icon_name = self._gtk_helper.icon_exist(norm_name)
            if icon_name:
                return icon_name

            tmp_cat_name = category_name.split(".")[-1]
            for name in [
                tmp_cat_name,
                f"{norm_name}-symbolic",
                f"preferences-{norm_name}-symbolic",
            ]:
                if icon_theme.has_icon(name):
                    return name
            return "preferences-system-symbolic"

    return ControlCenter
