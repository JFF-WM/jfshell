from src.shared.i18n import tr




def get_ui_class():
    from gi.repository import Gtk, Adw, GObject, Pango
    from typing import Any, List, Dict
    from ._helpers import ControlCenterHelpers
    from . import _values as values
    from src.shared import theme_mode

    class ControlCenterUI:
        """Builds the window: a sidebar of categories and a page of settings.

        The layout follows the GNOME Human Interface Guidelines: an
        AdwNavigationSplitView that folds into one pane on narrow windows,
        AdwPreferencesPage/Group/Row for the settings, a banner for unsaved
        changes and dialogs for anything that asks a question.
        """

        def __init__(self, plugin_instance):
            self.p = plugin_instance
            self.gtk = Gtk
            self.adw = Adw
            self._helpers = ControlCenterHelpers(plugin_instance)
            self.parent = self._helpers.parent
            self._mode_switch = None

        # ------------------------------------------------------------------ window

        def create_window(self):
            """Initializes the main window: sidebar on the left, settings on the right."""
            win = self.adw.ApplicationWindow()
            win.add_css_class("control-center-window")
            win.set_title(tr("JFShell Control Center"))
            win.set_default_size(900, 640)
            # Small enough to be usable on a narrow screen.
            win.set_size_request(360, 360)

            split_view = self.adw.NavigationSplitView()
            split_view.set_min_sidebar_width(220)
            split_view.set_max_sidebar_width(300)
            split_view.set_sidebar_width_fraction(0.3)
            split_view.set_sidebar(self._create_sidebar_page())
            split_view.set_content(self._create_content_page())
            self.p.split_view = split_view

            # Narrow windows show one pane at a time, with a back button.
            narrow = self.adw.Breakpoint.new(
                self.adw.BreakpointCondition.parse("max-width: 600sp")
            )
            narrow.add_setter(split_view, "collapsed", True)
            win.add_breakpoint(narrow)

            self.p.toast_overlay = self.adw.ToastOverlay.new()
            self.p.toast_overlay.set_child(split_view)
            win.set_content(self.p.toast_overlay)

            self._install_shortcuts(win)
            win.connect("map", self.sync_color_scheme)
            return win

        def _create_sidebar_page(self):
            header = self.adw.HeaderBar()
            header.set_title_widget(self.adw.WindowTitle.new(tr("Settings"), ""))

            search_button = self.gtk.ToggleButton(icon_name="tabler-search-symbolic")
            search_button.set_tooltip_text(tr("Search (Ctrl+F)"))
            header.pack_start(search_button)

            self.p.search_entry = self.gtk.SearchEntry(
                placeholder_text=tr("Search settings")
            )
            self.p.search_entry.set_hexpand(True)
            self.p.search_entry.connect("search-changed", self.p.on_search_changed)
            self.p.search_bar = self.gtk.SearchBar()
            self.p.search_bar.set_child(self.p.search_entry)
            self.p.search_bar.connect_entry(self.p.search_entry)
            search_button.bind_property(
                "active",
                self.p.search_bar,
                "search-mode-enabled",
                GObject.BindingFlags.BIDIRECTIONAL,
            )
            self.p.search_bar.connect(
                "notify::search-mode-enabled", self._on_search_mode_changed
            )

            listbox = self.gtk.ListBox()
            listbox.add_css_class("navigation-sidebar")
            listbox.set_selection_mode(self.gtk.SelectionMode.SINGLE)
            listbox.set_filter_func(self._row_filter)
            listbox.set_header_func(self._row_header)
            listbox.set_placeholder(self._create_no_results())
            listbox.connect("row-selected", self.p.on_row_selected)
            self.p.sidebar_list = listbox

            scrolled = self.gtk.ScrolledWindow(vexpand=True)
            scrolled.set_policy(self.gtk.PolicyType.NEVER, self.gtk.PolicyType.AUTOMATIC)
            scrolled.set_child(listbox)

            toolbar = self.adw.ToolbarView()
            toolbar.add_top_bar(header)
            toolbar.add_top_bar(self.p.search_bar)
            toolbar.set_content(scrolled)
            return self.adw.NavigationPage.new(toolbar, tr("Settings"))

        def _create_content_page(self):
            header = self.adw.HeaderBar()
            self.p.content_title = self.adw.WindowTitle.new("", "")
            header.set_title_widget(self.p.content_title)

            # Edits wait here until they are saved; a banner says so.
            self.p.banner = self.adw.Banner.new(tr("You have unsaved changes"))
            self.p.banner.set_button_label(tr("Save"))
            self.p.banner.set_revealed(False)
            self.p.banner.connect("button-clicked", lambda _b: self.p.save_dirty())

            self.p.content_stack = self.gtk.Stack(vexpand=True, hexpand=True)
            self.p.content_stack.set_transition_type(
                self.gtk.StackTransitionType.CROSSFADE
            )

            toolbar = self.adw.ToolbarView()
            toolbar.add_top_bar(header)
            toolbar.add_top_bar(self.p.banner)
            toolbar.set_content(self.p.content_stack)
            self.p.content_page = self.adw.NavigationPage.new(toolbar, tr("Settings"))
            return self.p.content_page

        def _create_no_results(self):
            status = self.adw.StatusPage(
                icon_name="tabler-search-symbolic",
                title=tr("No Results"),
                description=tr("Try a different search term."),
            )
            status.add_css_class("compact")
            return status

        def _install_shortcuts(self, win):
            controller = self.gtk.ShortcutController.new()
            for accel, callback in (
                ("<Control>s", lambda *_: self.p.save_dirty() or True),
                ("<Control>f", lambda *_: self._open_search() or True),
            ):
                controller.add_shortcut(
                    self.gtk.Shortcut.new(
                        self.gtk.ShortcutTrigger.parse_string(accel),
                        self.gtk.CallbackAction.new(callback),
                    )
                )
            win.add_controller(controller)

        def _open_search(self):
            self.p.search_bar.set_search_mode(True)
            self.p.search_entry.grab_focus()

        def _on_search_mode_changed(self, search_bar, _pspec):
            if not search_bar.get_search_mode():
                self.p.search_entry.set_text("")

        def sync_color_scheme(self, win: Gtk.Widget) -> bool:
            """Match libadwaita's light/dark palette to the active JFShell theme.

            Adw widgets (HeaderBar, PreferencesGroup, ActionRow) take their colours
            from libadwaita's palette, which follows the system colour scheme and
            not the JFShell CSS theme. A dark theme on a light palette gives light
            rows holding light text. The theme's text colour tells us which palette
            fits: light text means a dark theme.
            """
            if win is None or win is not self.p.win:
                return False
            if not hasattr(win, "get_color"):
                return False
            rgba = win.get_color()
            luminance = 0.2126 * rgba.red + 0.7152 * rgba.green + 0.0722 * rgba.blue
            dark = luminance > 0.5
            self.adw.StyleManager.get_default().set_color_scheme(
                self.adw.ColorScheme.FORCE_DARK
                if dark
                else self.adw.ColorScheme.FORCE_LIGHT
            )
            self.p.logger.info(
                f"Control Center: libadwaita palette set to "
                f"{'dark' if dark else 'light'} (text luminance {luminance:.2f})"
            )
            return False

        # ----------------------------------------------------------------- sidebar

        def create_sidebar_row(self, ui_key: str) -> Gtk.ListBoxRow:
            """An icon and a name; ``row.ui_key`` says which page it opens."""
            row = self.gtk.ListBoxRow()
            row.ui_key = ui_key  # pyright: ignore

            box = self.gtk.Box(orientation=self.gtk.Orientation.HORIZONTAL, spacing=12)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            icon = self.gtk.Image.new_from_icon_name(self.p.get_icon_for_category(ui_key))
            label = self.gtk.Label(label=values.category_title(ui_key), xalign=0)
            label.set_hexpand(True)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(icon)
            box.append(label)
            row.set_child(box)
            return row

        def _row_filter(self, row) -> bool:
            query = self.p.search_entry.get_text() if self.p.search_entry else ""
            if not query.strip():
                return True
            return values.matches(query, self.p.search_index.get(row.ui_key, ""))

        def _row_header(self, row, before) -> None:
            """The plugins get a heading, below the categories of the shell itself."""
            first_plugin = row.ui_key not in values.PINNED and (
                before is None or before.ui_key in values.PINNED
            )
            if not first_plugin:
                row.set_header(None)
                return
            heading = self.gtk.Label(label=tr("Plugins"), xalign=0)
            heading.add_css_class("heading")
            heading.set_margin_top(12)
            heading.set_margin_bottom(6)
            heading.set_margin_start(12)
            row.set_header(heading)

        # --------------------------------------------------------- appearance page

        def _create_choice_row(
            self, title: str, subtitle: str, options: List[str], current: str, on_selected
        ) -> Adw.ComboRow:
            row = self.adw.ComboRow(title=title, subtitle=subtitle)
            row.set_model(self.gtk.StringList.new(options))
            if current in options:
                row.set_selected(options.index(current))
            # Connected last: choosing the current value above must not apply it.
            row.connect("notify::selected", lambda r, _p: on_selected(r))
            return row

        def _on_mode(self, mode: str) -> None:
            """Dark or light was turned on, maybe by the Home page."""
            self._mode_switch.set_active(mode == theme_mode.DARK)

        def _create_mode_rows(self) -> List[Gtk.Widget]:
            """The dark mode switch, and the theme of each mode."""
            css = self.p.plugins.get("css_generator")
            if css is None:
                return []
            switch = self.adw.SwitchRow(
                title=tr("Dark mode"),
                subtitle=tr(
                    "Also changes the applications that follow the system. "
                    "The Home page has a button for it."
                ),
            )
            switch.set_active(css.mode() == theme_mode.DARK)

            def on_switched(row, _pspec) -> None:
                css.set_mode(theme_mode.DARK if row.get_active() else theme_mode.LIGHT)

            switch.connect("notify::active", on_switched)
            if self._mode_switch is None:
                css.add_mode_listener(self._on_mode)
            self._mode_switch = switch
            rows: List[Gtk.Widget] = [switch]
            choices: List[Gtk.Widget] = []
            modes = css.themes()
            for mode, title, words in (
                (
                    theme_mode.DARK,
                    tr("Dark theme"),
                    tr("The look of JFShell in dark mode."),
                ),
                (
                    theme_mode.LIGHT,
                    tr("Light theme"),
                    tr("The look of JFShell in light mode."),
                ),
            ):
                choices.append(
                    self._create_choice_row(
                        title,
                        words,
                        [name for name in modes if modes[name] == mode],
                        css.theme_of(mode),
                        lambda row, mode=mode: css.choose_theme(
                            mode, self._helpers.selected_text(row)
                        ),
                    )
                )
            if css.has_jff_theme():
                rows.append(self._create_jff_colors_row(css, choices))
            rows += choices
            for row in rows:
                row.add_css_class("control-center-setting-row")
            return rows

        def _create_jff_colors_row(self, css, choices: List[Gtk.Widget]) -> Gtk.Widget:
            """The switch for the colours of jff, which replace those of a theme."""
            switch = self.adw.SwitchRow(
                title=tr("Colours of jff"),
                subtitle=tr(
                    "Draw with the theme of jff's config, as its borders, "
                    "tabs and notices do. Off: the themes below."
                ),
            )

            def show(on: bool) -> None:
                for row in choices:
                    row.set_sensitive(not on)

            def on_switched(row, _pspec) -> None:
                css.follow_jff(row.get_active())
                show(row.get_active())

            switch.set_active(css.follows_jff())
            show(css.follows_jff())
            switch.connect("notify::active", on_switched)
            return switch

        def _create_gsettings_theme_row(
            self,
            title: str,
            subtitle: str,
            schema: str,
            key: str,
            theme_dirs: list[str],
        ) -> Adw.ComboRow:
            theme_names = self._helpers._list_fs_themes(theme_dirs)
            current_theme = self._helpers._get_current_gsettings_theme(schema, key)
            found = bool(theme_names)
            row = self._create_choice_row(
                title,
                subtitle,
                theme_names or [tr("(No themes found)")],
                current_theme,
                lambda r: self._helpers._on_gsettings_theme_selected(r, schema, key),
            )
            row.add_css_class("control-center-setting-row")
            if not found:
                row.set_sensitive(False)
            return row

        def create_theme_page(self) -> Adw.PreferencesPage:
            """Appearance: changes apply at once, there is nothing to save."""
            page = self.adw.PreferencesPage()
            group = self.adw.PreferencesGroup(
                title=tr("Style"),
                description=tr(
                    "Choose how JFShell and your GTK applications look. "
                    "Changes apply right away."
                ),
            )
            for row in self._create_mode_rows():
                group.add(row)
            group.add(
                self._create_gsettings_theme_row(
                    title=tr("GTK Theme"),
                    subtitle=tr("Used by GTK 3 and GTK 4 applications."),
                    schema="org.gnome.desktop.interface",
                    key="gtk-theme",
                    theme_dirs=[
                        "/usr/share/themes",
                        "~/.local/share/themes",
                        "~/.themes",
                    ],
                )
            )
            group.add(
                self._create_gsettings_theme_row(
                    title=tr("Icon Theme"),
                    subtitle=tr("Used by applications for their icons."),
                    schema="org.gnome.desktop.interface",
                    key="icon-theme",
                    theme_dirs=["/usr/share/icons", "~/.local/share/icons", "~/.icons"],
                )
            )
            page.add(group)
            return page

        # ----------------------------------------------------------- settings rows

        def _default_at(self, path: List[str]) -> Any:
            """The value a setting has in the default config, or None."""
            node: Any = self.parent.hints
            try:
                for key in path:
                    node = node[key]
            except (KeyError, TypeError, IndexError):
                return None
            return node

        def watch(self, widget, category_name: str) -> None:
            """Marks the category as edited whenever the control changes."""

            def changed(*_args):
                self.p.mark_dirty(category_name)

            if isinstance(widget, self.adw.SwitchRow):
                widget.connect("notify::active", changed)
            elif isinstance(widget, self.adw.SpinRow):
                widget.connect("notify::value", changed)
            elif isinstance(widget, self.adw.ComboRow):
                widget.connect("notify::selected", changed)
            else:
                widget.connect("changed", changed)

        def _add_to(self, container, row) -> None:
            if isinstance(container, self.adw.ExpanderRow):
                container.add_row(row)
            else:
                container.add(row)

        def create_setting_row(self, key: str, value: Any, path: List[str]):
            """One setting as a row. Returns ``(row, control)``; control is None if read-only."""
            hint = self._helpers._get_hint_for_path(self.parent.hints, *path)
            title = values.pretty(key)
            value = values.bool_like(value, self._default_at(path))
            declared = self.parent.declared.get(tuple(path))
            options = declared.options if declared else None
            kind = "combo" if options else values.setting_kind(key, value)

            if kind == "switch":
                row = self.adw.SwitchRow(title=title, subtitle=hint)
                row.set_active(bool(value))
                return row, row

            if kind == "spin":
                is_int = isinstance(value, int)
                low, high = -1e9, 1e9
                if declared and declared.min is not None:
                    low = float(declared.min)
                if declared and declared.max is not None:
                    high = float(declared.max)
                adjustment = self.gtk.Adjustment.new(
                    float(value), low, high, 1.0 if is_int else 0.1, 10.0, 0.0
                )
                digits = 0 if is_int else max(1, len(str(value).split(".")[-1]))
                row = self.adw.SpinRow.new(adjustment, 1.0, digits)
                row.set_title(title)
                row.set_subtitle(hint)
                row.value_kind = "int" if is_int else "float"  # pyright: ignore
                return row, row

            if kind == "combo":
                options = options or values.combo_options(value)
                row = self.adw.ComboRow(title=title, subtitle=hint)
                row.set_model(self.gtk.StringList.new(options))
                if value in options:
                    row.set_selected(options.index(value))
                return row, row

            if kind in ("entry", "list"):
                is_list = kind == "list"
                row = self.adw.EntryRow(
                    title=tr("{title} (separated by commas)", title=title)
                    if is_list
                    else title
                )
                row.set_text(", ".join(map(str, value)) if is_list else value)
                row.value_kind = values.list_kind(value) if is_list else "str"  # pyright: ignore
                # An unset number is an empty entry; what is typed becomes a number.
                if value == "" and declared and declared.type in ("int", "float"):
                    row.value_kind = None  # pyright: ignore
                if hint:
                    row.set_tooltip_text(hint)
                return row, row

            row = self.adw.ActionRow(title=title, subtitle=str(value))
            row.set_use_markup(False)
            return row, None

        def create_list_rows(
            self,
            container,
            widget_list: List[Dict[str, Any]],
            data_list: List[Dict[str, Any]],
            current_path: List[str],
            category_name: str,
        ) -> None:
            """A list of items with a name and a command: one expandable row each."""
            name_hint = self._helpers._get_hint_for_path(
                self.parent.hints, *current_path, "name"
            )
            cmd_hint = self._helpers._get_hint_for_path(
                self.parent.hints, *current_path, "cmd"
            )
            for i, item_dict in enumerate(data_list):
                item_key = list(item_dict.keys())[0] if item_dict else f"item_{i + 1}"
                fallback = values.pretty(item_key)

                expander = self.adw.ExpanderRow(
                    title=item_dict.get("name") or fallback,
                    subtitle=str(item_dict.get("cmd", "")),
                )
                expander.set_use_markup(False)

                name_row = self.adw.EntryRow(title=tr("Name"))
                name_row.set_text(item_dict.get("name", ""))
                name_row.value_kind = "str"  # pyright: ignore
                cmd_row = self.adw.EntryRow(title=tr("Command"))
                cmd_row.set_text(item_dict.get("cmd", ""))
                cmd_row.value_kind = "str"  # pyright: ignore
                if name_hint:
                    name_row.set_tooltip_text(name_hint)
                if cmd_hint:
                    cmd_row.set_tooltip_text(cmd_hint)

                # The row shows what is typed, so it stays accurate before saving.
                name_row.connect(
                    "changed",
                    lambda r, e=expander, f=fallback: e.set_title(r.get_text() or f),
                )
                cmd_row.connect("changed", lambda r, e=expander: e.set_subtitle(r.get_text()))
                self.watch(name_row, category_name)
                self.watch(cmd_row, category_name)

                expander.add_row(name_row)
                expander.add_row(cmd_row)
                self._add_to(container, expander)
                widget_list.append({"name_entry": name_row, "cmd_entry": cmd_row})

        def populate_rows(
            self,
            container,
            widget_dict: Dict[str, Any],
            data: Dict[str, Any],
            current_path: List[str],
            category_name: str,
        ) -> None:
            """Adds a row for every setting in ``data``; sections nest as expander rows."""
            for key, value in data.items():
                if values.is_hint_key(key):
                    continue
                new_path = current_path + [key]
                hint = self._helpers._get_hint_for_path(
                    self.parent.hints, *new_path
                )
                if isinstance(value, dict):
                    expander = self.adw.ExpanderRow(title=values.pretty(key), subtitle=hint)
                    expander.set_use_markup(False)
                    widget_dict[key] = {}
                    self.populate_rows(
                        expander, widget_dict[key], value, new_path, category_name
                    )
                    self._add_to(container, expander)
                elif isinstance(value, list) and value and all(
                    isinstance(item, dict) for item in value
                ):
                    expander = self.adw.ExpanderRow(title=values.pretty(key), subtitle=hint)
                    expander.set_use_markup(False)
                    widget_dict[key] = []
                    self.create_list_rows(
                        expander, widget_dict[key], value, new_path, category_name
                    )
                    self._add_to(container, expander)
                else:
                    row, control = self.create_setting_row(key, value, new_path)
                    row.add_css_class("control-center-setting-row")
                    self._add_to(container, row)
                    if control is not None:
                        widget_dict[key] = control
                        self.watch(control, category_name)

    return ControlCenterUI
