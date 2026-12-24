"""The launcher: pinned and recent apps, every app, search and power."""

import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # pyright: ignore

from src.shared import user_picture
from src.shared.i18n import tr

from ._apps import ago_text
from ._discover_view import Colours, DiscoverPage, Shelf

ICON = 52
RESULTS_SHOWN = 6
# How much taller the pages may get so that the shelf of the home page fits
SHELF_ROOM = 130
FALLBACK_ICON = "application-x-executable"

# action: name, icon, what the button to confirm says ("" asks nothing)
POWER = (
    ("suspend", tr("Suspend"), "tabler-zzz-symbolic", ""),
    ("logout", tr("Log out"), "tabler-logout-symbolic", tr("Log out now?")),
    ("reboot", tr("Reboot"), "tabler-refresh-symbolic", tr("Reboot now?")),
    ("shutdown", tr("Shut down"), "tabler-power-symbolic", tr("Shut down now?")),
)
PANEL = (
    ("restart_panel", tr("Restart panel"), "tabler-rocket-symbolic", ""),
    ("exit_panel", tr("Exit panel"), "tabler-x-symbolic", tr("Close the panel?")),
)
# The button that changes the layout, named after what it changes to
LAYOUTS = {
    "single": (
        "panel_mode",
        tr("Single panel"),
        "tabler-layout-bottombar-symbolic",
        "",
    ),
    "classic": ("panel_mode", tr("Two panels"), "tabler-layout-navbar-symbolic", ""),
}


def _label(text: str = "", css: str = "") -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    if css:
        label.add_css_class(css)
    return label


def _box(vertical: bool = False, spacing: int = 0) -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=spacing)


def _clear(box: Gtk.Widget) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def _mark(widget: Gtk.Widget, css: str, on: bool) -> None:
    (widget.add_css_class if on else widget.remove_css_class)(css)


def app_image(app: Any, pixels: int) -> Gtk.Image:
    """The icon of an app, or a generic one when the theme does not have it."""
    icon = app.get_icon()
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if icon is None or (isinstance(icon, Gio.ThemedIcon) and not theme.has_gicon(icon)):
        icon = Gio.ThemedIcon.new(FALLBACK_ICON)
    image = Gtk.Image.new_from_gicon(icon)
    image.set_pixel_size(pixels)
    return image


class LauncherView(Gtk.Box):
    """
    Args:
        on_action: Called as ``on_action(name, value)``: ``open`` (an app),
            ``install`` (a Flathub result), ``search`` (the text), ``filter``
            (name and state), ``discover`` (the name of a list of Flathub),
            ``close``, ``store``, ``settings``, ``jff_settings``, ``lock``, ``panel_mode`` and the ones of ``POWER`` and ``PANEL``.
        on_menu: Called as ``on_menu(widget, app)`` for a right click.
        add_cursor: Gives a widget the pointer cursor.
        columns: Apps in a row.
        height: Height of the pages, in pixels.
        buttons: Which of ``store`` (the site of Flathub) and ``jff_settings``
            there are.
        filters: State of ``show_ignored`` and ``only_flatpak``.
        other_mode: The panel mode that is not in use, a key of ``LAYOUTS``.
    """

    def __init__(
        self,
        on_action: Callable[[str, Any], None],
        on_menu: Callable[[Gtk.Widget, Any], None],
        add_cursor: Callable[[Gtk.Widget], None],
        columns: int,
        height: int,
        buttons: List[str],
        filters: Mapping[str, bool],
        other_mode: str,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.add_css_class("launcher")
        self._on_action = on_action
        self._on_menu = on_menu
        self._add_cursor = add_cursor
        self._columns = columns
        self._shown: Dict[str, Any] = {}
        self._results: List[Any] = []
        self._result_rows: List[Gtk.Widget] = []
        self._selected = 0
        self._before_power = "home"
        self._before_search = "home"
        self._height = height
        self._other_mode = other_mode
        self._colours = Colours()

        self.search = Gtk.SearchEntry(placeholder_text=tr("Search apps"))
        self.search.add_css_class("launcher-search")
        self.search.connect("search-changed", self._on_typed)
        self.search.connect("activate", lambda *_: self.open_selected())
        self.search.connect("stop-search", lambda *_: self._on_escape())
        # Typing anywhere in the launcher searches.
        self.search.set_key_capture_widget(self)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self.search.set_hexpand(True)
        top = _box(spacing=8)
        top.append(self.search)
        top.append(self._build_switch())
        self.append(top)

        self.pages = Gtk.Stack(vexpand=True)
        self.pages.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.pages.set_transition_duration(130)
        self.pages.set_size_request(-1, height)
        self.pages.add_named(self._build_home(), "home")
        self.pages.add_named(self._build_all(filters), "all")
        self.pages.add_named(self._build_discover(buttons), "discover")
        self.pages.add_named(self._build_results(), "results")
        self.pages.add_named(self._build_power(), "power")
        self.append(self.pages)
        self.append(self._build_footer(buttons))

    # ---- Pieces ----------------------------------------------------------

    def _button(self, child, css: str, on_click, tooltip: str = "") -> Gtk.Button:
        button = Gtk.Button()
        if isinstance(child, str) and child.endswith("-symbolic"):
            child = Gtk.Image.new_from_icon_name(child)
        if isinstance(child, str):
            button.set_label(child)
        else:
            button.set_child(child)
        button.add_css_class(css)
        button.set_valign(Gtk.Align.CENTER)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        self._add_cursor(button)
        return button

    def _do(self, action: str) -> Callable[[], None]:
        return lambda: self._on_action(action, None)

    def _scroller(self, child: Gtk.Widget) -> Gtk.ScrolledWindow:
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_child(child)
        return scroller

    def _heading(self, text: str, button: Optional[Gtk.Widget] = None) -> Gtk.Box:
        line = _box(spacing=8)
        label = _label(text, "launcher-heading")
        label.set_hexpand(True)
        line.append(label)
        if button:
            line.append(button)
        return line

    def _right_click(self, widget: Gtk.Widget, app: Any) -> None:
        gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)

        def pressed(gesture, *_):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._on_menu(widget, app)

        gesture.connect("pressed", pressed)
        widget.add_controller(gesture)

    def _tile(self, app: Any) -> Gtk.Button:
        name = Gtk.Label(label=app.get_name())
        name.add_css_class("launcher-tile-name")
        name.set_wrap(True)
        name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        name.set_justify(Gtk.Justification.CENTER)
        name.set_lines(2)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_max_width_chars(12)
        name.set_valign(Gtk.Align.START)
        content = _box(vertical=True, spacing=8)
        content.append(app_image(app, ICON))
        content.append(name)
        tile = self._button(
            content, "launcher-tile", lambda: self._on_action("open", app)
        )
        tile.set_valign(Gtk.Align.FILL)
        tile.set_tooltip_text(app.get_name())
        self._right_click(tile, app)
        return tile

    def _fill_grid(self, grid: Gtk.Grid, apps: List[Any]) -> None:
        _clear(grid)
        for index, app in enumerate(apps):
            grid.attach(
                self._tile(app), index % self._columns, index // self._columns, 1, 1
            )
        for column in range(len(apps), self._columns):
            grid.attach(Gtk.Box(), column, 0, 1, 1)  # keeps the tiles their size

    @staticmethod
    def _grid() -> Gtk.Grid:
        grid = Gtk.Grid(row_spacing=4, column_spacing=4)
        grid.set_column_homogeneous(True)
        return grid

    # ---- Pages -----------------------------------------------------------

    def _build_switch(self) -> Gtk.Widget:
        """Between the apps here and the ones of Flathub."""
        switch = _box()
        switch.add_css_class("launcher-tabs")
        self.switch = {}
        group = None
        for page, text in (("home", tr("Apps")), ("discover", tr("Discover"))):
            button = Gtk.ToggleButton(label=text, active=page == "home", group=group)
            group = group or button
            button.connect("clicked", lambda _b, page=page: self._on_switched(page))
            self._add_cursor(button)
            self.switch[page] = button
            switch.append(button)
        return switch

    def _on_switched(self, page: str) -> None:
        self.show_page(page)  # first: an empty text goes back to the page before
        self.search.set_text("")
        self.search.grab_focus()

    def _install(self, hit: Dict) -> None:
        self._on_action("install", hit)

    def _build_discover(self, buttons: List[str]) -> Gtk.Widget:
        self.discover = DiscoverPage(
            self._colours,
            self._install,
            lambda name: self._on_action("discover", name),
            self._button,
            self._do("store") if "store" in buttons else None,
        )
        self.discover_scroll = self._scroller(self.discover)
        return self.discover_scroll

    def _build_home(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=8)
        page.append(self._heading(tr("Pinned")))
        self.pinned = self._grid()
        page.append(self.pinned)
        self.no_pins = _label(
            tr("Right-click an app and choose Pin to keep it here"), "launcher-note"
        )
        page.append(self.no_pins)
        more = _box(spacing=4)
        more.append(Gtk.Label(label=tr("All apps")))
        more.append(Gtk.Image.new_from_icon_name("tabler-chevron-right-symbolic"))
        self.recent_heading = self._heading(
            tr("Recent"),
            self._button(more, "launcher-link", lambda: self.show_page("all")),
        )
        self.recent_heading.set_margin_top(8)
        page.append(self.recent_heading)
        self.recent = self._grid()
        page.append(self.recent)
        self.shelf = Shelf(
            self._colours,
            self._install,
            lambda: self.show_page("discover"),
            self._button,
        )
        self.shelf.set_margin_top(8)
        page.append(self.shelf)
        self._home = page
        self.home_scroll = self._scroller(page)
        return self.home_scroll

    def _build_all(self, filters: Mapping[str, bool]) -> Gtk.Widget:
        page = _box(vertical=True, spacing=8)
        line = _box(spacing=8)
        line.append(
            self._button(
                "tabler-chevron-left-symbolic",
                "launcher-icon-button",
                lambda: self.show_page("home"),
                tr("Back"),
            )
        )
        self.all_title = _label(tr("All apps"), "launcher-heading")
        self.all_title.set_hexpand(True)
        line.append(self.all_title)
        for key, text in (
            ("only_flatpak", tr("Only Flatpaks")),
            ("show_ignored", tr("Show ignored")),
        ):
            pill = Gtk.ToggleButton(label=text, active=bool(filters.get(key)))
            pill.add_css_class("launcher-pill")
            pill.connect(
                "toggled",
                lambda b, key=key: self._on_action("filter", (key, b.get_active())),
            )
            self._add_cursor(pill)
            line.append(pill)
        page.append(line)
        self.all = self._grid()
        self.all_scroll = self._scroller(self.all)
        page.append(self.all_scroll)
        return page

    def _build_results(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=8)
        self.best = _box(vertical=True)
        self.others = _box(vertical=True, spacing=2)
        self.store = _box(vertical=True, spacing=2)
        self.nothing = _label("", "launcher-note")
        for part in (self.best, self.nothing, self.others, self.store):
            page.append(part)
        self.results_scroll = self._scroller(page)
        return self.results_scroll

    def _build_power(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=16)
        line = _box(spacing=8)
        line.append(
            self._button(
                "tabler-chevron-left-symbolic",
                "launcher-icon-button",
                self._leave_power,
                tr("Back"),
            )
        )
        line.append(_label(tr("Power"), "launcher-heading"))
        page.append(line)
        tiles = _box(spacing=10)
        tiles.set_homogeneous(True)
        for action, name, icon, question in POWER:
            content = _box(vertical=True, spacing=10)
            content.append(Gtk.Image(icon_name=icon, pixel_size=34))
            content.append(Gtk.Label(label=name))
            tiles.append(
                self._button(content, "launcher-power", self._asks(action, question))
            )
        page.append(tiles)
        line = _box(spacing=10)
        line.set_homogeneous(True)
        for action, name, icon, question in (LAYOUTS[self._other_mode], *PANEL):
            content = _box(spacing=10)
            content.set_halign(Gtk.Align.CENTER)
            content.append(Gtk.Image.new_from_icon_name(icon))
            content.append(Gtk.Label(label=name))
            line.append(
                self._button(content, "launcher-panel", self._asks(action, question))
            )
        page.append(line)

        self.question = _label("", "launcher-heading")
        self.question.set_hexpand(True)
        self.confirm = _box(spacing=8)
        self.confirm.add_css_class("launcher-confirm")
        self.confirm.append(self.question)
        self.confirm.append(
            self._button(
                tr("Cancel"), "launcher-pill", lambda: self.confirm.set_visible(False)
            )
        )
        self.confirm_button = self._button("", "launcher-pill", self._on_confirmed)
        self.confirm_button.add_css_class("danger")
        self.confirm.append(self.confirm_button)
        self.confirm.set_visible(False)
        page.append(self.confirm)
        return page

    def _build_footer(self, buttons: List[str]) -> Gtk.Box:
        footer = _box(spacing=6)
        footer.add_css_class("launcher-footer")
        user = GLib.get_user_name()
        avatar = Adw.Avatar.new(40, user, True)
        avatar.set_valign(Gtk.Align.CENTER)
        user_picture.show_on(avatar)
        footer.append(avatar)
        name = _label(user, "launcher-user-name")
        name.set_hexpand(True)
        footer.append(name)
        for action, icon, tooltip in (
            ("settings", "tabler-adjustments-symbolic", tr("Panel settings")),
            ("jff_settings", "tabler-device-desktop-symbolic", tr("jff settings")),
            ("lock", "tabler-lock-symbolic", tr("Lock the screen")),
        ):
            if action in ("settings", "lock") or action in buttons:
                footer.append(
                    self._button(
                        icon, "launcher-icon-button", self._do(action), tooltip
                    )
                )
        footer.append(
            self._button(
                "tabler-power-symbolic",
                "launcher-icon-button",
                self._toggle_power,
                tr("Power"),
            )
        )
        return footer

    # ---- Apps ------------------------------------------------------------

    def show_apps(self, pinned: List[Any], recent: List[Any], every: List[Any]) -> None:
        """The home page and the page with every app. A grid is only built again
        when its apps changed."""
        self._fill_when_new("pinned", self.pinned, pinned)
        self._fill_when_new("recent", self.recent, recent)
        self.pinned.set_visible(bool(pinned))
        self.no_pins.set_visible(not pinned)
        self._every = every
        self.all_title.set_label(tr("All apps · {count}", count=len(every)))
        if self.pages.get_visible_child_name() == "all":
            self._fill_when_new("all", self.all, every)
        self._fit()

    def show_list(self, name: str, hits: Optional[List[Dict]]) -> None:
        """The apps of a list of Flathub, None when it did not answer."""
        self.discover.show_hits(name, hits)

    def show_shelf(self, hits: List[Dict]) -> None:
        """The trending apps on the home page."""
        self.shelf.show_hits(hits)
        self._fit()

    def _fit(self) -> None:
        """The pages are tall enough for the home page, within reason."""
        width = max(self.pages.get_width(), self.get_size_request()[0] - 20, 1)
        _least, needed, *_ = self._home.measure(Gtk.Orientation.VERTICAL, width)
        most = self._height + (SHELF_ROOM if self.shelf.get_visible() else 0)
        self.pages.set_size_request(-1, min(max(self._height, needed), most))

    def _fill_when_new(self, key: str, grid: Gtk.Grid, apps: List[Any]) -> None:
        now = [(app.get_id(), app.get_name(), app.icon) for app in apps]
        if self._shown.get(key) != now:
            self._shown[key] = now
            self._fill_grid(grid, apps)

    def show_page(self, name: str) -> None:
        if name == "all":
            self._fill_when_new("all", self.all, self._every)
        elif name == "discover":
            self.discover.start()
        if name in ("home", "all", "discover"):
            self.switch["discover" if name == "discover" else "home"].set_active(True)
        self.pages.set_visible_child_name(name)

    def start(self) -> None:
        """The launcher opens: the home page, from the top, ready to type."""
        self.search.set_text("")
        self.confirm.set_visible(False)
        self.show_page("home")
        self.shelf.rewind()
        for scroller in (self.home_scroll, self.all_scroll, self.discover_scroll):
            scroller.get_vadjustment().set_value(0)
        self.search.grab_focus()

    # ---- Search ----------------------------------------------------------

    @property
    def text(self) -> str:
        return self.search.get_text().strip()

    def _on_typed(self, _entry) -> None:
        if not self.text and self.pages.get_visible_child_name() == "results":
            self.show_page(self._before_search)
        self._on_action("search", self.text)

    def show_results(self, apps: List[Any], opened: Mapping[str, float]) -> None:
        """
        Args:
            apps: The apps that fit, the best first.
            opened: When each app was opened last, by its id.
        """
        _clear(self.best)
        _clear(self.others)
        _clear(self.store)
        self._results = apps[:RESULTS_SHOWN]
        self._result_rows = []
        self._selected = 0
        for index, app in enumerate(self._results):
            row = self._result(app, index == 0, opened.get(app.get_id()))
            self._result_rows.append(row)
            if index == 1:
                self.others.append(_label(tr("Also found"), "launcher-section"))
            (self.best if index == 0 else self.others).append(row)
        self.nothing.set_visible(not apps)
        self.nothing.set_label(tr("No app here matches “{words}”", words=self.text))
        self._show_selected()
        self.results_scroll.get_vadjustment().set_value(0)
        page = self.pages.get_visible_child_name()
        if page != "results":
            self._before_search = "discover" if page == "discover" else "home"
        self.show_page("results")

    def _result(self, app: Any, best: bool, opened: Optional[float]) -> Gtk.Button:
        line = _box(spacing=14 if best else 12)
        line.append(app_image(app, 56 if best else 32))
        texts = _box(vertical=True, spacing=2)
        texts.set_hexpand(True)
        texts.set_valign(Gtk.Align.CENTER)
        texts.append(
            _label(app.get_name(), "launcher-best-name" if best else "launcher-name")
        )
        about = [app.get_generic_name()]
        if best:
            about.append(ago_text(opened, time.time()))
        note = " · ".join(part for part in about if part)
        if note:
            texts.append(_label(note, "launcher-note"))
        line.append(texts)
        hint = Gtk.Label(label=tr("Enter"))
        hint.add_css_class("launcher-key")
        hint.set_valign(Gtk.Align.CENTER)
        line.append(hint)
        row = self._button(line, "launcher-result", lambda: self._on_action("open", app))
        _mark(row, "best", best)
        row.set_focusable(False)  # the arrows move the choice, the entry keeps it
        row.hint = hint
        self._right_click(row, app)
        return row

    def show_store(self, hits: List[Dict]) -> None:
        """What Flathub has besides."""
        _clear(self.store)
        if hits:
            self.store.append(_label(tr("From Flathub"), "launcher-section"))
        for hit in hits:
            path = hit.get("_local_icon")
            image = (
                Gtk.Image.new_from_file(path)
                if path and os.path.exists(path)
                else Gtk.Image.new_from_icon_name("tabler-download-symbolic")
            )
            image.set_pixel_size(32)
            texts = _box(vertical=True, spacing=2)
            texts.set_hexpand(True)
            texts.append(_label(hit.get("name") or hit["app_id"], "launcher-name"))
            texts.append(
                _label(hit.get("summary") or tr("Not installed"), "launcher-note")
            )
            line = _box(spacing=12)
            line.add_css_class("launcher-store")
            line.append(image)
            line.append(texts)
            line.append(
                self._button(
                    tr("Install"),
                    "launcher-pill",
                    lambda hit=hit: self._on_action("install", hit),
                )
            )
            self.store.append(line)

    def _show_selected(self) -> None:
        for index, row in enumerate(self._result_rows):
            _mark(row, "selected", index == self._selected)
            row.hint.set_opacity(1.0 if index == self._selected else 0.0)

    def open_selected(self) -> None:
        if self.text and self._results:
            self._on_action("open", self._results[self._selected])

    # ---- Keys ------------------------------------------------------------

    def _on_key(self, _controller, key, _code, _state) -> bool:
        if key == Gdk.KEY_Escape:
            self._on_escape()
            return True
        if self.pages.get_visible_child_name() != "results" or not self._results:
            return False
        step = {Gdk.KEY_Down: 1, Gdk.KEY_Up: -1}.get(key)
        if step is None:
            return False
        self._selected = (self._selected + step) % len(self._results)
        self._show_selected()
        return True

    def _on_escape(self) -> None:
        """One step back: the question, the text, the page, then the launcher."""
        page = self.pages.get_visible_child_name()
        if page == "power" and self.confirm.get_visible():
            self.confirm.set_visible(False)
        elif page == "power":
            self._leave_power()
        elif self.text:
            self.search.set_text("")
        elif page in ("all", "discover"):
            self.show_page("home")
        else:
            self._on_action("close", None)

    # ---- Power -----------------------------------------------------------

    def _toggle_power(self) -> None:
        page = self.pages.get_visible_child_name()
        if page == "power":
            self._leave_power()
            return
        self._before_power = page
        self.confirm.set_visible(False)
        self.show_page("power")

    def _leave_power(self) -> None:
        self.show_page(self._before_power)
        self.search.grab_focus()

    def _asks(self, action: str, question: str) -> Callable[[], None]:
        def clicked() -> None:
            if not question:
                self._on_action(action, None)
                return
            name = next(row[1] for row in POWER + PANEL if row[0] == action)
            self._confirming = action
            self.question.set_label(question)
            self.confirm_button.set_label(name)
            self.confirm.set_visible(True)

        return clicked

    def _on_confirmed(self) -> None:
        self.confirm.set_visible(False)
        self._on_action(self._confirming, None)
