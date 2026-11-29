import os
from gi.repository import Gtk, Adw, Gdk  # pyright: ignore
from typing import Any, Dict

from . import _values as values


class ControlCenterHelpers:
    """
    Utility class for the ControlCenter plugin, responsible for translating
    configuration data structures into GTK widgets and retrieving metadata hints.
    """

    def __init__(self, center: Any) -> None:
        """
        Initializes the helper with a reference to the parent ControlCenter plugin.
        """
        self.parent = center
        self.parent.current_wp_css_provider = Gtk.CssProvider.new()

    def _get_hint_for_path(self, current_dict: Dict[str, Any], *keys: str) -> str:
        """
        Retrieves the hint/description for a given configuration path from the default configuration.
        """
        target_dict = current_dict
        for i, key in enumerate(keys[:-1]):
            if not isinstance(target_dict, dict) or key not in target_dict:
                key_name = key.replace("_", " ").capitalize()
                context = ".".join(keys[:i]) if i > 0 else "Root"
                self.parent.logger.debug(
                    f"Hint missing for intermediate key: '{key_name}' (Context: {context})"
                )
                return ""
            target_dict = target_dict[key]
        if not isinstance(target_dict, dict):
            self.parent.logger.debug(
                "Internal Error: Invalid path structure in default config."
            )
            return ""
        final_key = keys[-1]
        value_hint = target_dict.get(f"{final_key}_hint")
        if value_hint:
            return (
                "\n".join(value_hint)
                if isinstance(value_hint, (tuple, list))
                else str(value_hint)
            )
        target_section = target_dict.get(final_key)
        if isinstance(target_section, dict):
            section_hint = target_section.get("_section_hint")
            if section_hint:
                return (
                    "\n".join(section_hint)
                    if isinstance(section_hint, (tuple, list))
                    else str(section_hint)
                )
            if any(isinstance(v, list) for v in target_section.values()):
                list_hint = target_section.get("list_hint") or target_section.get(
                    "_items_hint"
                )
                if list_hint:
                    return (
                        "\n".join(list_hint)
                        if isinstance(list_hint, (tuple, list))
                        else str(list_hint)
                    )
            key_name = final_key.replace("_", " ").capitalize()
            return f"A configuration section for '{key_name}'."
        key_name = final_key.replace("_", " ").capitalize()
        context = ".".join(keys[:-1]) if len(keys) > 1 else "Root"
        self.parent.logger.debug(
            f"Hint missing for key: '{key_name}' (Context: {context})"
        )
        return ""

    def _list_fs_themes(self, dirs: list[str]) -> list[str]:
        themes = set()
        is_flatpak = os.path.exists("/.flatpak-info")

        resolved_dirs = []
        for d in dirs:
            expanded = os.path.expanduser(d)
            resolved_dirs.append(expanded)

            # Only system paths need the /run/host prefix in Flatpak
            # User paths (~/.local/share/...) are handled by the sandbox's home mapping
            if is_flatpak and expanded.startswith("/usr"):
                host_mirror = os.path.join("/run/host", expanded.lstrip("/"))
                resolved_dirs.append(host_mirror)

        for full_dir in resolved_dirs:
            if os.path.isdir(full_dir):
                try:
                    for item in os.listdir(full_dir):
                        full_path = os.path.join(full_dir, item)
                        if os.path.isdir(full_path) and not item.startswith("."):
                            # Check for valid GTK or Icon theme structure
                            if any(
                                [
                                    os.path.exists(
                                        os.path.join(full_path, "index.theme")
                                    ),
                                    os.path.exists(os.path.join(full_path, "gtk-4.0")),
                                    os.path.exists(os.path.join(full_path, "gtk-3.0")),
                                ]
                            ):
                                themes.add(item)
                except (PermissionError, FileNotFoundError):
                    continue
        return sorted(list(themes))

    def _get_current_gsettings_theme(self, schema: str, key: str) -> str:
        """Retrieves gsettings from the host if in Flatpak, otherwise locally."""
        is_flatpak = os.path.exists("/.flatpak-info")
        cmd_prefix = "flatpak-spawn --host " if is_flatpak else ""
        try:
            # Use subprocess for cleaner output handling than os.popen
            cmd = f"{cmd_prefix}gsettings get {schema} {key}"
            result = os.popen(f"{cmd} 2>/dev/null").read().strip()
            if result and result.startswith("'") and result.endswith("'"):
                return result[1:-1]
            return result
        except Exception:
            return ""

    def make_dialog(self, heading: str, body: str):
        """An AlertDialog, or a MessageDialog on a libadwaita older than 1.5."""
        parent = self.parent.win
        if hasattr(Adw, "AlertDialog"):
            dialog = Adw.AlertDialog(heading=heading, body=body)
            dialog._present = lambda: dialog.present(parent)  # pyright: ignore
        else:
            dialog = Adw.MessageDialog(transient_for=parent, heading=heading, body=body)
            dialog._present = dialog.present  # pyright: ignore
        return dialog

    def confirm(self, heading, body, accept_label, on_accept, destructive=False):
        """Asks before doing something that cannot be taken back, or that loses edits."""
        dialog = self.make_dialog(heading, body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("accept", accept_label)
        dialog.set_response_appearance(
            "accept",
            Adw.ResponseAppearance.DESTRUCTIVE
            if destructive
            else Adw.ResponseAppearance.SUGGESTED,
        )
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response", lambda _d, response: on_accept() if response == "accept" else None
        )
        dialog._present()

    @staticmethod
    def selected_text(widget):
        """The text of the chosen item of a combo row (or of a combo box)."""
        if isinstance(widget, Adw.ComboRow):
            item = widget.get_selected_item()
            return item.get_string() if item is not None else None
        return widget.get_active_text()

    def on_delete_config_clicked(self, button, category_name):
        """Asks to confirm removing a plugin's configuration."""
        self.confirm(
            f"Reset {values.pretty(category_name)} Settings?",
            f"This removes the settings of '{category_name}' from config.kdl and "
            "the plugin goes back to its defaults. This cannot be undone.",
            "Reset",
            lambda: self._execute_config_wipe(category_name),
            destructive=True,
        )

    def _execute_config_wipe(self, category_name: str) -> None:
        """Removes a plugin configuration section and resets to main grid."""
        full_config_key = self.parent.ui_key_to_plugin_id_map.get(category_name)

        if not full_config_key:
            return

        try:
            # Authoritative removal via the ConfigHandler
            self.parent.config_handler.remove_root_setting(full_config_key)
            self.parent.config = self.parent.config_handler.config_data

            self.display_notify(
                f"{values.pretty(category_name)} settings were reset.",
                "user-trash-full-symbolic",
            )

            # Rebuild the sidebar and the pages, and go back to the sidebar
            self.parent.logic.setup_categories()
            self.parent.split_view.set_show_content(False)

            self.parent.config_handler.save_config()

        except Exception as e:
            self.parent.logger.error(f"Failed to execute config wipe for {category_name}: {e}")
            self.display_notify(f"Error wiping configuration: {e}", "dialog-error")

    def display_notify(self, title: str, icon_name: str):
        if not self.parent.toast_overlay:
            print("ERROR: Cannot show toast. Adw.ToastOverlay not initialized.")
            return
        toast = Adw.Toast.new(title)
        if icon_name:
            pass
        self.parent.toast_overlay.add_toast(toast)

    def _on_add_field_clicked(self, row, group, category_name):
        """Asks for a path, a name and a value, and adds that setting to the page."""
        path_row = Adw.EntryRow(title="Path (optional, like layout.options)")
        key_row = Adw.EntryRow(title="Name")
        value_row = Adw.EntryRow(title="Value")
        fields = Gtk.ListBox()
        fields.add_css_class("boxed-list")
        fields.set_selection_mode(Gtk.SelectionMode.NONE)
        for entry_row in (path_row, key_row, value_row):
            fields.append(entry_row)

        dialog = self.make_dialog(
            "Add Custom Field", "Adds a setting that is not listed on this page."
        )
        dialog.set_extra_child(fields)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("add")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response):
            if response != "add":
                return
            key = key_row.get_text().strip()
            if not key:
                self.display_notify("A custom field needs a name.", "dialog-error")
                return
            self._add_dynamic_field(
                group,
                category_name,
                path_row.get_text().strip(),
                key,
                value_row.get_text(),
            )

        dialog.connect("response", on_response)
        dialog._present()

    def _add_dynamic_field(self, group, category_name, path, key, value):
        """A row for a field the user added; it is saved with the rest of the page."""
        fields = self.parent.widget_map[category_name].setdefault("_dynamic_fields", [])
        row = Adw.EntryRow(title=f"{path}.{key}" if path else key)
        row.set_text(value)

        remove_button = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
        remove_button.add_css_class("flat")
        remove_button.set_tooltip_text("Remove field")
        row.add_suffix(remove_button)

        field = (path, key, row)

        def on_remove(_button):
            group.remove(row)
            fields.remove(field)
            self.parent.mark_dirty(category_name)

        remove_button.connect("clicked", on_remove)
        group.add(row)
        fields.append(field)
        self.parent.ui.watch(row, category_name)
        self.parent.mark_dirty(category_name)

    def _on_gsettings_theme_selected(self, combobox, schema: str, key: str):
        selected_theme = self.selected_text(combobox)
        if not selected_theme or selected_theme == "(No themes found)":
            return

        is_flatpak = os.path.exists("/.flatpak-info")
        cmd_prefix = "flatpak-spawn --host " if is_flatpak else ""

        try:
            command = f"{cmd_prefix}gsettings set {schema} {key} '{selected_theme}'"
            os.system(command)

            display_name = key.replace("-", " ").capitalize()
            self.display_notify(
                f"{display_name} set to {selected_theme}.",
                "preferences-desktop-theme-symbolic",
            )
        except Exception as e:
            self.display_notify(
                f"Error applying {key.replace('-', ' ')}: {e}",
                "dialog-error-symbolic",
            )

    def _get_available_themes(self) -> list[str]:
        css_dir = os.path.expanduser("~/.local/share/jfshell/resources/themes/css")
        if not os.path.isdir(css_dir):
            return []
        return sorted(
            [
                f.split(".")[0]
                for f in os.listdir(css_dir)
                if os.path.isfile(os.path.join(css_dir, f)) and f.endswith(".css")
            ]
        )

    def _get_jfshell_css_path(self, theme_name: str) -> str:
        """Determines the full path to the JFShell custom CSS file."""
        return os.path.expanduser(
            f"~/.local/share/jfshell/resources/themes/css/{theme_name}.css"
        )

    def _on_theme_selected(self, combobox):
        """
        Handles the combobox selection, applies the theme *live* by reloading
        the JFShell custom CSS via Gtk.CssProvider, and saves the preference.
        """
        selected_theme = self.selected_text(combobox)
        if not selected_theme:
            return
        MAIN_CONFIG_KEY = "org.jfshell.panel"
        NESTED_CONFIG_KEY = "theme"
        DEFAULT_KEY = "default"
        css_path = self._get_jfshell_css_path(selected_theme)
        display = Gdk.Display.get_default()
        try:
            if self.parent.current_wp_css_provider is None:
                self.parent.current_wp_css_provider = Gtk.CssProvider()
            provider = self.parent.current_wp_css_provider
            provider.load_from_path(css_path)
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            self.parent.logger.info(
                f"JFShell CSS applied live: {selected_theme} from {css_path}"
            )
        except Exception as e:
            self.parent.logger.error(
                f"Failed to load/apply JFShell CSS theme '{selected_theme}': {e}",
                exc_info=True,
            )
            self.display_notify(
                f"Error applying JFShell theme: {e}", "dialog-error-symbolic"
            )
        try:
            self.parent.config_handler.set_root_setting(
                [MAIN_CONFIG_KEY, NESTED_CONFIG_KEY, DEFAULT_KEY], selected_theme
            )
            self.parent.config = self.parent.config_handler.config_data
            if hasattr(self.parent._panel_instance, "apply_theme"):
                self.parent._panel_instance.apply_theme(selected_theme)
            if "css_generator" in self.parent.plugins:
                self.parent.plugins["css_generator"].remove_themes()
        except Exception as e:
            self.display_notify(
                f"Error saving theme setting: {e}", "dialog-error-symbolic"
            )
        # The new theme's CSS lands asynchronously, so re-check the palette after it
        if self.parent.win is not None:
            self.parent.glib.timeout_add(
                500, self.parent.ui.sync_color_scheme, self.parent.win
            )

    def _generate_plugin_map(self, config):
        plugin_map = {}
        for full_id in config.keys():
            if full_id.startswith("org.jfshell.plugin."):
                short_name = full_id.split(".")[-1]
                plugin_map[short_name] = full_id
            else:
                plugin_map[full_id] = full_id
        return plugin_map

    def read_widget_value(self, widget):
        """The value a control holds, in the type the setting had when it was loaded."""
        if isinstance(widget, (Adw.SwitchRow, Gtk.Switch)):
            return widget.get_active()
        if isinstance(widget, (Adw.SpinRow, Gtk.SpinButton)):
            val = widget.get_value()
            if getattr(widget, "value_kind", None) == "float":
                return float(val)
            return int(val) if val == int(val) else val
        if isinstance(widget, (Adw.ComboRow, Gtk.ComboBoxText)):
            return self.selected_text(widget)
        if isinstance(widget, (Adw.EntryRow, Gtk.Entry)):
            return values.cast_text(widget.get_text(), getattr(widget, "value_kind", None))
        return None

    def _apply_widgets(self, category_name):
        """Copies what the controls of a category hold into the config in memory."""
        full_config_key = category_name
        plugin_map = self._generate_plugin_map(self.parent.default_config)
        if category_name in plugin_map:
            full_config_key = plugin_map[category_name]

        def update_config_from_widgets(config_dict, widget_dict):
            for key, value in widget_dict.items():
                if key == "_dynamic_fields":
                    continue
                if isinstance(value, dict):
                    if key in config_dict:
                        update_config_from_widgets(config_dict[key], value)
                elif isinstance(value, list):
                    if key in config_dict and isinstance(config_dict[key], list):
                        for i, list_item_widgets in enumerate(value):
                            if i < len(config_dict[key]):
                                cmd_entry = list_item_widgets.get("cmd_entry")
                                name_entry = list_item_widgets.get("name_entry")
                                if cmd_entry:
                                    config_dict[key][i]["cmd"] = self.read_widget_value(
                                        cmd_entry
                                    )
                                if name_entry:
                                    config_dict[key][i]["name"] = self.read_widget_value(
                                        name_entry
                                    )
                else:
                    new_value = self.read_widget_value(value)
                    if new_value is not None:
                        config_dict[key] = new_value

        if category_name not in self.parent.widget_map:
            return
        if not self.parent.config or full_config_key not in self.parent.config:
            return
        widget_map = self.parent.widget_map[category_name]
        update_config_from_widgets(self.parent.config[full_config_key], widget_map)
        for path_str, key, value_widget in widget_map.get("_dynamic_fields", []):
            current_level = self.parent.config[full_config_key]
            if path_str:
                for part in path_str.split("."):
                    current_level = current_level.setdefault(part, {})
            current_level[key] = self.read_widget_value(value_widget)

    def save_category(self, category_name):
        """Saves one category."""
        self._save([category_name])

    def save_dirty(self):
        """Saves every category that was edited, with a single write of config.kdl."""
        self._save(sorted(self.parent.dirty))

    def _save(self, categories):
        if not categories:
            return
        for category_name in categories:
            self._apply_widgets(category_name)
        try:
            self.parent.config_handler.save_config()
        except Exception as e:
            self.parent.logger.error(f"Failed to save settings: {e}")
            self.display_notify(f"Could not save the settings: {e}", "dialog-error")
            return
        self.parent.dirty.difference_update(categories)
        if not self.parent.dirty:
            self.parent.banner.set_revealed(False)
        self.display_notify("Settings saved.", "configure-symbolic")
