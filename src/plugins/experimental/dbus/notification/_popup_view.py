"""The card of a new notification: a compact row, with the picture above if any."""

import time
from typing import Any, Callable, List, NamedTuple, Optional

from gi.repository import GdkPixbuf, Gio, GLib, Gtk, Pango  # pyright: ignore

from src.shared.i18n import tr
from src.shared.level_capsule import Fill

from ._activate import file_to_open, is_urgent, parse_actions
from ._files import target_of
from ._groups import Notification, app_title, is_screenshot, picture_of
from ._history_view import body_text

ICON_SIZE = 42
BODY_LINES = 3
PADDING = 8
PICTURE_HEIGHTS = (90, 180)
TICK_MS = 40
_OPEN, _COPY, _FOLDER = "file:open", "file:copy", "file:folder"


class Action(NamedTuple):
    key: str
    label: str


def actions_of(notification: Notification) -> List[Action]:
    """The buttons: those of the app, else what can be done with a saved file."""
    raw = parse_actions(notification.get("actions"))
    own = [Action(*pair) for pair in zip(raw[::2], raw[1::2]) if pair[0] != "default"]
    if raw:
        return own
    path = file_to_open(notification)
    if not path:
        return []
    found = [Action(_FOLDER, tr("Folder"))]
    if picture_of(notification) == path:
        found.insert(0, Action(_COPY, tr("Copy")))
    if target_of(path) == path:
        found.insert(0, Action(_OPEN, tr("Open")))
    return found


def text_of(notification: Notification) -> str:
    """The text; the full path of a saved file becomes its name."""
    text = body_text(notification)
    path = file_to_open(notification)
    if path:
        text = text.replace(f"file://{path}", path).replace(path, path.split("/")[-1])
    return text


def sender_of(notification: Notification) -> str:
    if is_screenshot(notification):
        return tr("Screenshot")
    name = app_title(notification.get("app_name") or "")
    return "" if name == tr("Other") else name


def picture_height(width: int, size: tuple) -> int:
    """How tall a picture of ``size`` is shown when it is ``width`` wide."""
    low, high = PICTURE_HEIGHTS
    return min(max(round(width * size[1] / max(size[0], 1)), low), high)


def _label(text: str, css: str, lines: int = 1) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0, hexpand=True)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.add_css_class(css)
    if lines > 1:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(lines)
    return label


class PopupCard(Gtk.Box):
    """
    Args:
        width: Width of the card.
        seconds: How long it shows, None until it is closed.
        icon_of: Gives the icon widget of a notification.
        preview_of: Called as ``preview_of(path, width, height)``, gives the
            widget of a picture or None.
        on_open: Called when the card is clicked.
        on_action: Called with the key of an app's button.
        on_file: Called as ``on_file(what, path)`` with "open", "copy" or "folder".
        on_close: Called when the user closes it.
        on_expire: Called when its time is over.
    """

    def __init__(
        self,
        notification: Notification,
        width: int,
        seconds: Optional[float],
        icon_of: Callable[[Notification], Gtk.Image],
        preview_of: Callable[[str, int, int], Optional[Gtk.Widget]],
        on_open: Callable[[], None],
        on_action: Callable[[str], None],
        on_file: Callable[[str, str], None],
        on_close: Callable[[], None],
        on_expire: Callable[[], None],
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("notify-popup")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_size_request(width, -1)
        self.set_cursor_from_name("pointer")
        self.notification = notification
        self.paused = False
        self._on_action = on_action
        self._on_file = on_file
        self._on_expire = on_expire
        self._source = 0
        if is_urgent(notification):
            self.add_css_class("urgent")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=PADDING)
        for side in ("start", "end", "top", "bottom"):
            getattr(content, f"set_margin_{side}")(PADDING)
        picture = self._picture(preview_of, width - 2 * PADDING - 2)
        if picture is not None:
            self.add_css_class("with-picture")
            content.append(picture)
        content.append(self._row(icon_of, on_close, picture is not None))
        buttons = self._buttons()
        if buttons is not None:
            content.append(buttons)
        self.append(content)

        click = Gtk.GestureClick(button=0)

        def released(gesture, _count, x, y):
            if not self.contains(x, y):
                return
            (on_open if gesture.get_current_button() == 1 else on_close)()

        click.connect("released", released)
        self.add_controller(click)

        self._seconds = seconds
        if seconds:
            self._left = float(seconds)
            self._line = Fill("notify-time")
            self._line.set_vexpand(False)
            self._line.set_size_request(-1, 3)
            self._line.show_part(1.0, False)
            self.append(self._line)
            self._last = time.monotonic()
            self._source = GLib.timeout_add(TICK_MS, self._tick)

    def _picture(self, preview_of, width: int) -> Optional[Gtk.Widget]:
        hints = self.notification.get("hints") or {}
        path = picture_of(self.notification)
        if not path or "image-data" in hints:
            return None
        size = GdkPixbuf.Pixbuf.get_file_info(path)
        if size[0] is None:
            return None
        return preview_of(path, width, picture_height(width, size[1:]))

    def _icon(self, icon_of, has_picture: bool) -> Gtk.Widget:
        saved = is_screenshot(self.notification) or (
            not self.notification.get("app_icon")
            and "screenshot" in (self.notification.get("summary") or "").lower()
        )
        if saved or has_picture and file_to_open(self.notification):
            name = "tabler-camera-symbolic" if saved else "tabler-photo-symbolic"
            icon = Gtk.Image.new_from_icon_name(name)
        else:
            icon = icon_of(self.notification)
        gicon = icon.get_gicon()
        name = icon.get_icon_name() or (
            gicon.get_names()[0] if isinstance(gicon, Gio.ThemedIcon) else ""
        )
        tile = Gtk.Box(valign=Gtk.Align.START, hexpand=False)
        tile.set_overflow(Gtk.Overflow.HIDDEN)
        tile.set_size_request(ICON_SIZE, ICON_SIZE)
        tile.add_css_class("notify-tile-icon")
        drawn = (name or "").endswith("-symbolic")
        if drawn:
            tile.add_css_class("drawn")
        icon.set_pixel_size(22 if drawn else ICON_SIZE)
        icon.set_hexpand(True)
        tile.append(icon)
        return tile

    def _row(self, icon_of, on_close, has_picture: bool) -> Gtk.Box:
        when = time.strftime("%H:%M")
        sender = sender_of(self.notification)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_valign(Gtk.Align.CENTER)
        texts.append(
            _label(f"{sender} · {when}" if sender else when, "notify-popup-note")
        )
        title = (self.notification.get("summary") or "").strip()
        if title:
            texts.append(_label(title, "notify-popup-title", 2))
        text = text_of(self.notification)
        if text:
            texts.append(_label(text, "notify-popup-text", BODY_LINES))

        close = Gtk.Button(valign=Gtk.Align.START)
        close.set_child(Gtk.Image.new_from_icon_name("tabler-x-symbolic"))
        close.add_css_class("notify-popup-close")
        close.set_tooltip_text(tr("Close"))
        close.connect("clicked", lambda _b: on_close())

        row = Gtk.Box(spacing=12)
        row.add_css_class("notify-popup-row")
        for widget in (self._icon(icon_of, has_picture), texts, close):
            row.append(widget)
        return row

    def _buttons(self) -> Optional[Gtk.Widget]:
        actions = actions_of(self.notification)
        if not actions:
            return None
        line = Gtk.FlowBox(
            homogeneous=True,
            selection_mode=Gtk.SelectionMode.NONE,
            row_spacing=6,
            column_spacing=6,
            max_children_per_line=min(len(actions), 3),
            min_children_per_line=min(len(actions), 2),
        )
        for number, action in enumerate(actions):
            label = Gtk.Label(label=action.label, ellipsize=Pango.EllipsizeMode.END)
            button = Gtk.Button(child=label)
            button.add_css_class("notify-popup-button")
            if number == 0:
                button.add_css_class("first")
            button.connect("clicked", self._clicked, action.key)
            line.append(button)
            line.get_child_at_index(number).set_focusable(False)
        return line

    def _clicked(self, button: Gtk.Button, key: str) -> None:
        if key not in (_OPEN, _COPY, _FOLDER):
            self._on_action(key)
            return
        if key == _COPY:
            button.get_child().set_label(tr("Copied"))
        self._on_file(key.partition(":")[2], file_to_open(self.notification))

    def _tick(self) -> bool:
        now = time.monotonic()
        if not self.paused:
            self._left -= now - self._last
        self._last = now
        if self._left > 0:
            self._line.show_part(self._left / self._seconds, False)
            return True
        self._source = 0
        self._on_expire()
        return False

    def stop(self) -> None:
        """No more countdown; call it before the card is thrown away."""
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0


class PopupStack(Gtk.Box):
    """The cards on the screen. The countdowns wait while the pointer is on them.

    Args:
        newest_last: The newest card at the bottom, for popups that open upwards.
    """

    def __init__(self, newest_last: bool):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._newest_last = newest_last
        self._inside = False
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: self._pause(True))
        motion.connect("leave", lambda *_: self._pause(False))
        self.add_controller(motion)

    def cards(self) -> List[Any]:
        found, child = [], self.get_first_child()
        while child is not None:
            found.append(child)
            child = child.get_next_sibling()
        return found

    def height(self) -> int:
        return self.measure(Gtk.Orientation.VERTICAL, -1).natural

    def _pause(self, paused: bool) -> None:
        self._inside = paused
        for card in self.cards():
            card.paused = paused

    def add(self, card: PopupCard, instead_of: Optional[PopupCard] = None) -> None:
        card.paused = self._inside
        if instead_of is not None:
            self.insert_child_after(card, instead_of)
            self.drop(instead_of)
        elif self._newest_last:
            self.append(card)
        else:
            self.prepend(card)

    def drop(self, card: PopupCard) -> None:
        card.stop()
        self.remove(card)
