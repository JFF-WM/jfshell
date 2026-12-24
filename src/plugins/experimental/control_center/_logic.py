from src.shared.i18n import tr




def get_logic_class():
    from gi.repository import Gtk, Adw
    from typing import Dict, Any, List
    from . import _schemas
    from . import _values as values

    class ControlCenterLogic:
        def __init__(self, plugin_instance):
            self.p = plugin_instance

        def setup_categories(self):
            """Fills the sidebar with the categories and the stack with their pages."""
            p = self.p
            p.widget_map = {}
            p.category_rows = {}
            p.ui_key_to_plugin_id_map = {}
            p.search_index = {}
            p.shown = {}
            p.schemas = p.load_schemas()
            p.hints = _schemas.hint_tree(p.default_config, p.schemas)
            p.declared = {
                (plugin_id, *path): setting
                for plugin_id, schema in p.schemas.items()
                for path, setting in schema.settings.items()
            }
            p.dirty.clear()
            p.banner.set_revealed(False)

            while child := p.sidebar_list.get_first_child():
                p.sidebar_list.remove(child)
            while child := p.content_stack.get_first_child():
                p.content_stack.remove(child)

            if not p.config:
                status = Adw.StatusPage(
                    icon_name="tabler-adjustments-symbolic",
                    title=tr("No Configuration Found"),
                    description=tr("Make sure config.kdl exists and is valid."),
                )
                p.content_stack.add_named(status, "no_config")
                p.content_stack.set_visible_child_name("no_config")
                p.content_title.set_title(tr("Settings"))
                return

            self._add_category(
                values.THEME_KEY,
                p.ui.create_theme_page(),
                "theme",
                "appearance theme style look dark light mode gtk icon jfshell css "
                + tr("appearance theme style look dark light mode icon"),
            )

            # Plugins with a .kdl file are listed even with nothing in config.kdl
            for full_config_key in sorted(
                set(p.config) | set(p.schemas),
                key=lambda name: (name != values.PANEL_KEY, name),
            ):
                if full_config_key.startswith(values.PLUGIN_PREFIX):
                    ui_key = full_config_key.split(".")[-1]
                else:
                    ui_key = full_config_key
                if ui_key == values.THEME_KEY:
                    continue
                data = p.config.get(full_config_key, {})
                if full_config_key == values.PANEL_KEY:
                    # the theme is chosen under Appearance
                    data = {k: v for k, v in data.items() if k != values.THEME_KEY}
                schema = p.schemas.get(full_config_key)
                if schema:
                    data = _schemas.page_data(data, schema)
                p.shown[ui_key] = data
                p.ui_key_to_plugin_id_map[ui_key] = full_config_key
                blob = values.build_search_blob(
                    values.category_title(ui_key),
                    data,
                    lambda *keys: p.helper._get_hint_for_path(p.hints, *keys),
                    [full_config_key],
                )
                self._add_category(
                    ui_key, self.create_content_page(ui_key, data), full_config_key, blob
                )

            # Open the first category without leaving the sidebar on a narrow window.
            first = p.sidebar_list.get_row_at_index(0)
            if first is not None:
                p._populating = True
                try:
                    p.sidebar_list.select_row(first)
                finally:
                    p._populating = False
                self.show_category(first.ui_key, reveal=False)

        def _add_category(self, ui_key: str, page, plugin_id: str, blob: str) -> None:
            p = self.p
            p.ui_key_to_plugin_id_map.setdefault(ui_key, plugin_id)
            row = p.ui.create_sidebar_row(ui_key)
            p.sidebar_list.append(row)
            p.category_rows[ui_key] = row
            p.search_index[ui_key] = blob
            p.content_stack.add_named(page, ui_key)

        def show_category(self, ui_key: str, reveal: bool = True) -> None:
            """Shows a category's page; on a narrow window it also leaves the sidebar."""
            p = self.p
            title = values.category_title(ui_key)
            p.content_stack.set_visible_child_name(ui_key)
            p.content_title.set_title(title)
            p.content_page.set_title(title)
            if reveal:
                p.split_view.set_show_content(True)

        def create_content_page(
            self, category_name: str, data: Dict[str, Any]
        ) -> Adw.PreferencesPage:
            """The page of one plugin: status, its settings, custom fields and reset."""
            p = self.p
            full_config_key = p.ui_key_to_plugin_id_map.get(
                category_name, category_name
            )
            page = Adw.PreferencesPage()
            description = p.helper._get_hint_for_path(p.hints, full_config_key)
            if description:
                page.set_description(description)

            plugin_id = p.ui_key_to_plugin_id_map.get(category_name)
            manageable = (
                full_config_key.startswith(values.PLUGIN_PREFIX)
                and category_name != "control_center"
            )
            if manageable:
                page.add(self._create_status_group(category_name, plugin_id))

            p.widget_map[category_name] = {}
            widget_map = p.widget_map[category_name]

            # Plain settings go in one group, every section gets a group of its own.
            sections = {
                key: value
                for key, value in data.items()
                if not values.is_hint_key(key)
                and (
                    isinstance(value, dict)
                    or (
                        isinstance(value, list)
                        and value
                        and all(isinstance(item, dict) for item in value)
                    )
                )
            }
            general = Adw.PreferencesGroup()
            if sections:
                general.set_title(tr("General"))
            plain = {
                key: value
                for key, value in data.items()
                if not values.is_hint_key(key) and key not in sections
            }
            if plain:
                p.ui.populate_rows(
                    general, widget_map, plain, [full_config_key], category_name
                )
                page.add(general)

            for key, value in sections.items():
                path: List[str] = [full_config_key, key]
                group = Adw.PreferencesGroup(
                    title=values.pretty(key),
                    description=p.helper._get_hint_for_path(p.hints, *path),
                )
                if isinstance(value, dict):
                    widget_map[key] = {}
                    p.ui.populate_rows(group, widget_map[key], value, path, category_name)
                else:
                    widget_map[key] = []
                    p.ui.create_list_rows(group, widget_map[key], value, path, category_name)
                page.add(group)

            page.add(self._create_custom_fields_group(category_name))
            if manageable:
                page.add(self._create_reset_group(category_name))
            return page

        def _create_status_group(self, category_name: str, plugin_id: str):
            group = Adw.PreferencesGroup()
            disabled_list = self.p.config_handler.get_root_setting(
                ["plugins", "disabled"], []
            )
            is_enabled = plugin_id.split(".")[-1] not in disabled_list

            row = Adw.SwitchRow(
                title=tr("Enabled"),
                subtitle=tr("Turn this plugin on or off right away."),
            )
            row.add_css_class("control-center-plugin-enable-switch")
            row.set_active(is_enabled)
            row.connect("notify::active", self._on_plugin_enable_toggled, category_name)
            group.add(row)
            return group

        def _create_custom_fields_group(self, category_name: str):
            group = Adw.PreferencesGroup(
                title=tr("Custom Fields"),
                description=tr("Settings that are not listed above."),
            )
            add_row = Adw.ActionRow(title=tr("Add Custom Field…"))
            add_row.add_prefix(Gtk.Image.new_from_icon_name("tabler-plus-symbolic"))
            add_row.set_activatable(True)
            add_row.connect(
                "activated", self.p._on_add_field_clicked, group, category_name
            )
            group.add(add_row)
            return group

        def _create_reset_group(self, category_name: str):
            group = Adw.PreferencesGroup()
            row = Adw.ActionRow(
                title=tr("Reset Settings"),
                subtitle=tr(
                    "Remove this plugin's section from config.kdl. "
                    "Its defaults are used again."
                ),
            )
            button = Gtk.Button(label=tr("Reset…"), valign=Gtk.Align.CENTER)
            button.add_css_class("destructive-action")
            button.connect(
                "clicked", self.p.helper.on_delete_config_clicked, category_name
            )
            row.add_suffix(button)
            group.add(row)
            return group

        def on_search_changed(self, search_entry):
            """Hides the categories that have nothing for the search words."""
            self.p.sidebar_list.invalidate_filter()
            self.p.sidebar_list.invalidate_headers()

        def _on_plugin_enable_toggled(self, switch, gparam, category_name):
            """Handles persistent plugin state changes."""
            plugin_id = self.p.ui_key_to_plugin_id_map.get(category_name)
            if not plugin_id:
                return

            is_enabled = switch.get_active()
            try:
                plugin_name = plugin_id.split(".")[-1]
                disabled_list_path = ["plugins", "disabled"]
                current_list = self.p.config_handler.get_root_setting(
                    disabled_list_path, []
                )
                new_list = list(current_list)

                if is_enabled and plugin_name in new_list:
                    new_list.remove(plugin_name)
                    self.p.config_handler.update_config(disabled_list_path, new_list)
                    self.p.plugin_loader.reload_plugin(plugin_name)
                elif not is_enabled and plugin_name not in new_list:
                    new_list.append(plugin_name)
                    self.p.config_handler.update_config(disabled_list_path, new_list)
                    self.p.plugin_loader.disable_plugin(plugin_name)

                toast = Adw.Toast.new(
                    tr("{name} is now on.", name=values.pretty(category_name))
                    if is_enabled
                    else tr("{name} is now off.", name=values.pretty(category_name))
                )
                self.p.toast_overlay.add_toast(toast)
            except Exception as e:
                self.p.logger.error(f"Failed to toggle plugin {plugin_id}: {e}")
                switch.set_active(not is_enabled)

    return ControlCenterLogic
