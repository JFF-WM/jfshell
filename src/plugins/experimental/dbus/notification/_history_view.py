"""The notifications page: one card for each app."""

import html
import re
from datetime import date
from typing import Any, Callable, List, Optional

from gi.repository import Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from ._groups import (
    Group,
    Notification,
    Thread,
    cleared_text,
    group_by_app,
    picture_of,
    threads,
    time_text,
)

LIST_HEIGHT = 430
COLUMNS = 4
TILE = (96, 58)
THREADS_SHOWN = 2
MESSAGES_SHOWN = 2
_TAG = re.compile(r"<[^>]*>")


def _label(text: str = "", css: str = "", lines: int = 1) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    if css:
        label.add_css_class(css)
    if lines > 1:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(lines)
        label.set_max_width_chars(40)
    return label


def _box(vertical: bool = False, spacing: int = 0) -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=spacing)


def _clear(box: Gtk.Box) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def body_text(notification: Notification) -> str:
    """The text without its markup."""
    return html.unescape(_TAG.sub("", notification.get("body") or "")).strip()


class HistoryPage(Gtk.Box):
    """
    Args:
        on_open: Called with the notification the user clicked.
        on_clear: Called with the notifications to clear, None for all of them.
        on_undo: Called to bring back the ones cleared last.
        on_quiet: Called when the user switches Do Not Disturb.
        icon_of: Gives the icon widget of a notification.
        preview_of: Called as ``preview_of(path, width, height)``, gives the
            widget of a picture or None.
        add_cursor: Gives a widget the pointer cursor.
    """

    def __init__(
        self,
        on_open: Callable[[Notification], None],
        on_clear: Callable[[Optional[List[Notification]]], None],
        on_undo: Callable[[], None],
        on_quiet: Callable[[], None],
        icon_of: Callable[[Notification], Gtk.Image],
        preview_of: Callable[[str, int, int], Optional[Gtk.Widget]],
        add_cursor: Callable[[Gtk.Widget], None],
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("notify-page")
        self._on_open = on_open
        self._on_clear = on_clear
        self._icon_of = icon_of
        self._preview_of = preview_of
        self._add_cursor = add_cursor
        self._items: List[Notification] = []
        self._open_groups: set = set()

        header = _box(spacing=6)
        title = _label(tr("Notifications"), "notify-title")
        title.set_hexpand(True)
        self.quiet_button = self._button(
            "tabler-bell-off-symbolic", "notify-icon-button", "", on_quiet
        )
        self.clear_button = self._button(
            "tabler-trash-symbolic",
            "notify-icon-button",
            tr("Clear all"),
            lambda: self._on_clear(None),
        )
        for widget in (title, self.quiet_button, self.clear_button):
            header.append(widget)
        self.append(header)

        self.quiet_note = _label(tr("Do Not Disturb is on: no pop-ups"), "notify-quiet")
        self.append(self.quiet_note)

        self.groups = _box(vertical=True, spacing=8)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(LIST_HEIGHT)
        scroller.set_vexpand(True)
        scroller.set_child(self.groups)
        empty = _box(vertical=True, spacing=8)
        empty.set_valign(Gtk.Align.CENTER)
        empty.add_css_class("notify-empty")
        empty.append(Gtk.Image(icon_name="tabler-bell-symbolic", pixel_size=40))
        empty.append(Gtk.Label(label=tr("No notifications")))
        self.content = Gtk.Stack(vexpand=True)
        self.content.set_vhomogeneous(False)
        self.content.add_named(scroller, "list")
        self.content.add_named(empty, "empty")
        self.append(self.content)

        self.undo_label = _label()
        self.undo_label.set_hexpand(True)
        self.undo_bar = _box(spacing=10)
        self.undo_bar.add_css_class("notify-undo")
        self.undo_bar.append(self.undo_label)
        undo = Gtk.Button(label=tr("Undo"))
        undo.add_css_class("notify-pill")
        undo.connect("clicked", lambda *_: on_undo())
        add_cursor(undo)
        self.undo_bar.append(undo)
        self.undo_bar.set_visible(False)
        self.append(self.undo_bar)

    # ---- Pieces ----------------------------------------------------------

    def _button(
        self, child: Any, css: str, tooltip: str, on_click: Callable[[], None]
    ) -> Gtk.Button:
        button = Gtk.Button()
        button.set_child(
            Gtk.Image.new_from_icon_name(child) if isinstance(child, str) else child
        )
        button.add_css_class(css)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        self._add_cursor(button)
        return button

    def _clear_button(self, items: List[Notification], tooltip: str) -> Gtk.Button:
        """The ✕ that shows while the mouse is over what it clears."""
        button = self._button(
            "tabler-x-symbolic", "notify-clear", tooltip, lambda: self._on_clear(items)
        )
        button.set_valign(Gtk.Align.START)
        return button

    # ---- State -----------------------------------------------------------

    def show_quiet(self, quiet: bool) -> None:
        self.quiet_note.set_visible(quiet)
        (
            self.quiet_button.add_css_class
            if quiet
            else self.quiet_button.remove_css_class
        )("on")
        self.quiet_button.set_tooltip_text(
            tr("Turn Do Not Disturb off") if quiet else tr("Do Not Disturb")
        )

    def show_undo(self, count: int) -> None:
        """Offers to bring back ``count`` notifications, 0 hides the offer."""
        self.undo_bar.set_visible(count > 0)
        self.undo_label.set_label(cleared_text(count))

    def show_history(self, items: List[Notification]) -> None:
        self._items = items
        _clear(self.groups)
        for group in group_by_app(items):
            self.groups.append(self._build_group(group))
        self.clear_button.set_visible(bool(items))
        self.content.set_visible_child_name("list" if items else "empty")

    def fold(self) -> None:
        """Closes every group."""
        self._open_groups.clear()

    def _toggle(self, key: str) -> None:
        self._open_groups ^= {key}
        self.show_history(self._items)

    # ---- Groups ----------------------------------------------------------

    def _build_group(self, group: Group) -> Gtk.Box:
        is_open = group.key in self._open_groups
        if group.is_screenshots:
            content, hidden = self._build_tiles(group.items, is_open)
            icon = Gtk.Image.new_from_icon_name("tabler-camera-symbolic")
        else:
            content, hidden = self._build_threads(group.items, is_open)
            icon = self._icon_of(group.items[0])
        icon.set_pixel_size(20)
        icon.add_css_class("notify-app-icon")

        line = _box(spacing=10)
        line.append(icon)
        line.append(_label(group.title, "notify-app"))
        if len(group.items) > 1:
            line.append(_label(str(len(group.items)), "notify-note"))
        line.append(Gtk.Box(hexpand=True))
        line.append(
            _label(time_text(group.items[0]["timestamp"], date.today()), "notify-note")
        )
        header = _box(spacing=4)
        if hidden or is_open:
            line.append(
                Gtk.Image.new_from_icon_name(
                    f"tabler-chevron-{'up' if is_open else 'down'}-symbolic"
                )
            )
            head = self._button(
                line,
                "notify-row",
                tr("Show less") if is_open else tr("Show all"),
                lambda: self._toggle(group.key),
            )
            head.set_hexpand(True)
            header.append(head)
        else:
            line.set_hexpand(True)
            header.append(line)
        header.append(
            self._clear_button(group.items, tr("Clear {title}", title=group.title))
        )
        header.add_css_class("notify-hover")

        card = _box(vertical=True, spacing=8)
        card.add_css_class("calendar-card")
        card.add_css_class("notify-group")
        card.append(header)
        card.append(content)
        return card

    def _build_tiles(self, items: List[Notification], is_open: bool):
        """The screenshots as pictures. Gives the grid and how many are not in it."""
        grid = Gtk.Grid(row_spacing=8, column_spacing=8)
        grid.set_column_homogeneous(True)
        fit = is_open or len(items) <= COLUMNS
        shown = items if fit else items[: COLUMNS - 1]
        for index, item in enumerate(shown):
            grid.attach(self._build_tile(item), index % COLUMNS, index // COLUMNS, 1, 1)
        hidden = len(items) - len(shown)
        if hidden:
            more = Gtk.Label(label=f"+{hidden}")
            tile = self._button(
                more,
                "notify-more",
                tr("Show {hidden} more", hidden=hidden),
                lambda: self._toggle("screenshots"),
            )
            tile.set_size_request(*TILE)
            grid.attach(tile, COLUMNS - 1, 0, 1, 1)
        for column in range(len(shown) + bool(hidden), COLUMNS):
            grid.attach(Gtk.Box(), column, 0, 1, 1)  # keeps the tiles their size
        return grid, hidden

    def _build_tile(self, item: Notification) -> Gtk.Overlay:
        path = picture_of(item)
        picture = self._preview_of(path, *TILE) if path else None
        when = time_text(item["timestamp"], date.today())
        if picture is None:
            picture = Gtk.Image.new_from_icon_name("tabler-photo-symbolic")
            tooltip = tr("{when} · the file is gone", when=when)
        else:
            picture.set_halign(Gtk.Align.FILL)
            tooltip = f"{when} · {path.rsplit('/', 1)[-1]}"
        tile = self._button(
            picture, "notify-tile", tooltip, lambda: self._on_open(item)
        )
        tile.set_size_request(*TILE)
        clear = self._clear_button([item], tr("Clear this one"))
        clear.set_halign(Gtk.Align.END)
        clear.add_css_class("over")
        overlay = Gtk.Overlay()
        overlay.add_css_class("notify-hover")
        overlay.set_child(tile)
        overlay.add_overlay(clear)
        return overlay

    def _build_threads(self, items: List[Notification], is_open: bool):
        """The conversations of an app. Gives the box and how many messages are
        not in it."""
        box = _box(vertical=True, spacing=4)
        everything = threads(items)
        shown = everything if is_open else everything[:THREADS_SHOWN]
        count = 0
        for thread in shown:
            messages = thread.items if is_open else thread.items[:MESSAGES_SHOWN]
            count += len(messages)
            box.append(
                self._build_thread(thread, messages, is_open, alone=len(items) == 1)
            )
        return box, len(items) - count

    def _build_thread(
        self,
        thread: Thread,
        messages: List[Notification],
        is_open: bool,
        alone: bool,
    ) -> Gtk.Box:
        """
        Args:
            messages: The ones to show, the newest first.
            alone: The only notification of its app, whose header already has the
                time and the ✕.
        """
        texts = _box(vertical=True, spacing=2)
        top = _box(spacing=8)
        top.append(_label(thread.title or tr("Notification"), "notify-heading"))
        if len(thread.items) > 1:
            top.append(
                _label(tr("{count} messages", count=len(thread.items)), "notify-note")
            )
        top.append(Gtk.Box(hexpand=True))
        if not alone:
            when = time_text(thread.items[0]["timestamp"], date.today())
            top.append(_label(when, "notify-note"))
        texts.append(top)
        for message in reversed(messages):  # as in a chat, the newest last
            text = body_text(message)
            if text:
                texts.append(_label(text, "notify-body", lines=6 if is_open else 2))
        button = self._button(
            texts, "notify-row", "", lambda: self._on_open(thread.items[0])
        )
        button.set_hexpand(True)
        row = _box(spacing=4)
        row.add_css_class("notify-hover")
        row.append(button)
        if not alone:
            row.append(self._clear_button(thread.items, tr("Clear")))
        return row
