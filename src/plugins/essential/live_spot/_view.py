"""Widgets of the live spot: a card per item, one of them shown."""

from typing import Any, Callable, Dict, List, Optional, Sequence

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from ._model import IDLE, Item

TONES = ("red", "amber", "green", "blue", "purple", "grey")
FADE_MS = 220
# Below this height there is no room for two lines.
TWO_LINES_HEIGHT = 40
ART_SCALE = 2
LOAD_TRIES = 3
RETRY_SECONDS = 2


class Tile(Gtk.Stack):
    """The icon on its colour, or the cover of what plays."""

    def __init__(self, size: int):
        super().__init__()
        self._size = size
        self._address = ""
        self._cancel: Optional[Gio.Cancellable] = None
        self.add_css_class("live-spot-tile")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_valign(Gtk.Align.CENTER)
        self.set_size_request(size, size)
        self.icon = Gtk.Image()
        self.picture = Gtk.Image(pixel_size=size)
        self.add_named(self.icon, "icon")
        self.add_named(self.picture, "picture")

    def show(self, item: Item) -> None:  # pyright: ignore
        self.icon.set_from_icon_name(item.icon)
        self.icon.set_pixel_size(round(self._size * (0.62 if item.tone else 0.8)))
        for tone in TONES:
            if tone == item.tone:
                self.add_css_class(tone)
            else:
                self.remove_css_class(tone)
        if item.art != self._address:
            self._address = item.art
            self.set_visible_child_name("icon")
            self._load(item.art)

    def _load(self, address: str, tries: int = LOAD_TRIES) -> None:
        if self._cancel is not None:
            self._cancel.cancel()
        self._cancel = None
        if not address:
            return
        cancel = self._cancel = Gio.Cancellable()
        side = self._size * ART_SCALE

        def failed() -> None:
            def again() -> None:
                if self._cancel is cancel:
                    self._load(address, tries - 1)

            if tries > 1 and not cancel.is_cancelled():
                GLib.timeout_add_seconds(RETRY_SECONDS, again)

        def scaled(_stream: Any, result: Any) -> None:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_stream_finish(result)
            except GLib.Error:
                failed()
                return
            if address != self._address:
                return
            # A video has a wide picture: its middle fills the square.
            width, height = pixbuf.get_width(), pixbuf.get_height()
            cut = min(width, height)
            square = pixbuf.new_subpixbuf(
                (width - cut) // 2, (height - cut) // 2, cut, cut
            )
            self.picture.set_from_paintable(Gdk.Texture.new_for_pixbuf(square.copy()))
            self.set_visible_child_name("picture")

        def opened(file: Any, result: Any) -> None:
            try:
                stream = file.read_finish(result)
            except GLib.Error:
                failed()
                return
            GdkPixbuf.Pixbuf.new_from_stream_at_scale_async(
                stream, side * 2, side * 2, True, cancel, scaled
            )

        Gio.File.new_for_uri(address).read_async(GLib.PRIORITY_DEFAULT, cancel, opened)


class Card(Gtk.Box):
    """One item. ``update`` writes only what changed."""

    def __init__(
        self,
        item: Item,
        height: int,
        max_chars: int,
        on_action: Callable[[str, str], None],
        add_cursor: Callable[[Gtk.Widget], None],
    ):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.item: Optional[Item] = None
        self._on_action = on_action
        self._add_cursor = add_cursor
        self._two_lines = height >= TWO_LINES_HEIGHT
        self.set_valign(Gtk.Align.CENTER)

        self.tile = Tile(max(18, min(34, height - 18)))
        self.title = self._label("live-spot-title", max_chars)
        self.detail = self._label("live-spot-detail", max_chars + 6)
        self.progress = Gtk.ProgressBar()
        self.progress.add_css_class("live-spot-progress")
        self.progress.set_margin_top(2)
        texts = Gtk.Box(
            orientation=(
                Gtk.Orientation.VERTICAL
                if self._two_lines
                else Gtk.Orientation.HORIZONTAL
            ),
            spacing=0 if self._two_lines else 8,
        )
        texts.set_valign(Gtk.Align.CENTER)
        texts.append(self.title)
        texts.append(self.detail)
        if self._two_lines:
            texts.append(self.progress)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        row.append(self.tile)
        row.append(texts)
        self.main = Gtk.Button()
        self.main.add_css_class("live-spot-main")
        self.main.set_child(row)
        self.main.set_valign(Gtk.Align.CENTER)
        self.main.connect("clicked", lambda _b: self._act("open"))
        add_cursor(self.main)
        self.append(self.main)
        self.buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.buttons.set_valign(Gtk.Align.CENTER)
        self.append(self.buttons)
        self.update(item)

    @staticmethod
    def _label(css: str, chars: int) -> Gtk.Label:
        label = Gtk.Label(xalign=0)
        label.add_css_class(css)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(chars)
        return label

    def _act(self, name: str) -> None:
        if self.item is not None:
            self._on_action(self.item.key, name)

    def update(self, item: Item) -> None:
        old, self.item = self.item, item
        if item == old:
            return
        if old is None or old.title != item.title:
            self.title.set_text(item.title)
        if old is None or old.detail != item.detail:
            self.detail.set_text(item.detail)
            self.detail.set_visible(bool(item.detail))
        if old is None or (old.icon, old.tone, old.art) != (
            item.icon,
            item.tone,
            item.art,
        ):
            self.tile.show(item)
        self.progress.set_visible(item.progress is not None)
        if item.progress is not None:
            self.progress.set_fraction(item.progress)
        if old is None or old.actions != item.actions:
            self._set_actions(item)

    def _set_actions(self, item: Item) -> None:
        child = self.buttons.get_first_child()
        while child is not None:
            self.buttons.remove(child)
            child = self.buttons.get_first_child()
        for action in item.actions:
            button = Gtk.Button()
            button.add_css_class("live-spot-action")
            if action.words:
                button.add_css_class("words")
                button.set_label(action.words)
            else:
                button.set_child(Gtk.Image(icon_name=action.icon, pixel_size=18))
                button.update_property([Gtk.AccessibleProperty.LABEL], [action.tip])
            button.set_tooltip_text(action.tip)
            button.connect("clicked", lambda _b, name=action.name: self._act(name))
            self._add_cursor(button)
            self.buttons.append(button)


class SpotView(Gtk.Box):
    """
    Args:
        height: Height of the panel.
        max_chars: Longest title, in characters.
        on_action: Called as ``on_action(item key, action name)``; a click on the
            item itself is ``open``.
        on_step: Called with 1 or -1 for the wheel.
        on_hide: Called with the key of the item to leave out until it is over.
        add_cursor: Gives a widget the pointer cursor.
    """

    def __init__(
        self,
        height: int,
        max_chars: int,
        on_action: Callable[[str, str], None],
        on_step: Callable[[int], None],
        on_hide: Callable[[str], None],
        add_cursor: Callable[[Gtk.Widget], None],
    ):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.add_css_class("live-spot")
        self.set_valign(Gtk.Align.CENTER)
        self.set_visible(False)
        self._height = height
        self._max_chars = max_chars
        self._on_action = on_action
        self._on_hide = on_hide
        self._add_cursor = add_cursor
        self._cards: Dict[str, Card] = {}
        self._dots: List[Gtk.Box] = []
        self._menu: Optional[Gtk.Popover] = None
        self.shown = ""

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(FADE_MS)
        self.stack.set_hhomogeneous(False)
        self.stack.set_interpolate_size(True)
        self.stack.set_halign(Gtk.Align.START)
        self.stack.connect("notify::transition-running", lambda *_: self._drop_old())
        self.append(self.stack)
        self.dots = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.dots.set_valign(Gtk.Align.CENTER)
        self.append(self.dots)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL
            | Gtk.EventControllerScrollFlags.DISCRETE
        )
        scroll.connect("scroll", lambda _c, _x, y: bool(on_step(1 if y > 0 else -1)))
        self.add_controller(scroll)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_right_click)
        self.add_controller(right)

    def show_items(self, order: Sequence[Item], index: int) -> None:
        """Shows ``order[index]``, with a dot per item when there are a few."""
        self.set_visible(index >= 0)
        if index < 0:
            self.shown = ""
            return
        item = order[index]
        card = self._cards.get(item.key)
        if card is None:
            card = Card(
                item,
                self._height,
                self._max_chars,
                self._on_action,
                self._add_cursor,
            )
            self._cards[item.key] = card
            self.stack.add_child(card)
        else:
            card.update(item)
        if self.shown != item.key:
            self.shown = item.key
            self.stack.set_visible_child(card)
            self._drop_old()
        self._show_dots([i for i in order if i.kind != IDLE], item)

    def _show_dots(self, live: Sequence[Item], shown: Item) -> None:
        count = len(live) if len(live) > 1 else 0
        while len(self._dots) < count:
            dot = Gtk.Box()
            dot.add_css_class("live-spot-dot")
            dot.set_halign(Gtk.Align.CENTER)
            self.dots.append(dot)
            self._dots.append(dot)
        while len(self._dots) > count:
            self.dots.remove(self._dots.pop())
        for dot, item in zip(self._dots, live):
            if item.key == shown.key:
                dot.add_css_class("shown")
            else:
                dot.remove_css_class("shown")
        self.dots.set_visible(count > 0)

    def _drop_old(self) -> None:
        """Removes the cards that have faded out."""
        if self.stack.get_transition_running():
            return
        for key in [k for k in self._cards if k != self.shown]:
            self.stack.remove(self._cards.pop(key))

    def _on_right_click(self, _gesture: Any, _count: int, x: float, _y: float) -> None:
        card = self._cards.get(self.shown)
        if card is None or card.item is None or card.item.kind == IDLE:
            return
        key = card.item.key
        self.close_menu()
        popover = self._menu = Gtk.Popover()
        popover.set_has_arrow(False)
        popover.add_css_class("dock-context-menu")
        button = Gtk.Button(label=tr("Hide until it is over"))
        button.set_has_frame(False)
        button.add_css_class("dock-menu-item")

        def hide(_button: Any) -> None:
            popover.popdown()
            self._on_hide(key)

        button.connect("clicked", hide)
        popover.set_child(button)
        popover.set_parent(self)
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = int(x), 0, 1, 1
        popover.set_pointing_to(spot)
        popover.popup()

    def close_menu(self) -> None:
        if self._menu is not None:
            self._menu.unparent()
            self._menu = None
