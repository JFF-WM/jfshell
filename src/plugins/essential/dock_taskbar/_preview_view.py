"""What the thumbnails look like: picture tiles, and a container as one window."""

from typing import Callable, Iterable, List, NamedTuple, Optional, Tuple

from gi.repository import Graphene, Gtk, Pango  # pyright: ignore

Size = Tuple[int, int]

TAB_ICON = 36  # width of a tab that only shows its icon
TAB_NAMED = 104  # and of one with its name, next to the tab in front
NAMED_TABS = 4  # with more tabs than this only the one in front has its name
TAB_FRONT = 170
BUTTON_ROOM = 31
NARROW_TILE = 120  # a tile this narrow only shows the icon


class Window(NamedTuple):
    """What a thumbnail shows of a window."""

    view: dict
    title: str
    set_icon: Callable[[Gtk.Image, int], None]


class Actions(NamedTuple):
    """What the thumbnails do; each is called with the view of a window."""

    focus: Callable[[dict], None]
    close: Callable[[dict], None]
    mute: Callable[[dict], None]
    menu: Callable[[Gtk.Widget, float, float, dict], None]
    peek: Callable[[dict, bool], None]


def fit(size: Size, room: Size, cover: bool = False) -> Size:
    """``size`` made as large as ``room`` allows, or to ``cover`` all of it."""
    width, height = max(size[0], 1), max(size[1], 1)
    scale = (max if cover else min)(room[0] / width, room[1] / height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def strip_width(count: int) -> int:
    """The least room for ``count`` tabs, two of them with a sound button."""
    other = TAB_NAMED if count <= NAMED_TABS else TAB_ICON
    return TAB_FRONT + (count - 1) * (other + 4) + 2 * BUTTON_ROOM


class Thumb(Gtk.Widget):
    """The picture of a window, centred in a room of a fixed size."""

    __gtype_name__ = "JFShellDockThumb"

    def __init__(self, size: Size, cover: bool):
        super().__init__(overflow=Gtk.Overflow.HIDDEN)
        self._size = size
        self._cover = cover
        self._paintable = None
        self.set_can_target(False)
        self.add_css_class("dock-preview-picture")

    def show_picture(self, paintable) -> None:
        self._paintable = paintable
        self.queue_draw()

    @property
    def empty(self) -> bool:
        return self._paintable is None

    def do_measure(self, orientation, _for_size):
        size = self._size[orientation == Gtk.Orientation.VERTICAL]
        return size, size, -1, -1

    def do_snapshot(self, snapshot) -> None:
        if self._paintable is None:
            return
        room = self.get_width(), self.get_height()
        shape = (
            self._paintable.get_intrinsic_width(),
            self._paintable.get_intrinsic_height(),
        )
        width, height = fit(shape, room, self._cover)
        place = Graphene.Point().init(
            (room[0] - width) // 2, (room[1] - height) // 2
        )
        snapshot.translate(place)
        self._paintable.snapshot(snapshot, width, height)


def _button(icon: str, css: str, tooltip: str, on_click) -> Gtk.Button:
    button = Gtk.Button(child=Gtk.Image.new_from_icon_name(icon))
    button.add_css_class("dock-preview-button")
    button.add_css_class(css)
    button.set_tooltip_text(tooltip)
    button.set_valign(Gtk.Align.CENTER)
    button.set_focusable(False)
    button.connect("clicked", lambda _b: on_click())
    return button


def _name(text: str) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0, hexpand=True)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_max_width_chars(1)  # takes the room there is, never asks for more
    label.add_css_class("dock-preview-title")
    return label


def _icon(window: Window, size: int) -> Gtk.Image:
    image = Gtk.Image()
    window.set_icon(image, size)
    return image


class SoundButton(Gtk.Button):
    """Shown while a window plays sound, or is muted; a click changes it."""

    def __init__(self, on_click: Callable[[], None]):
        super().__init__(visible=False, focusable=False, valign=Gtk.Align.CENTER)
        self._image = Gtk.Image()
        self.set_child(self._image)
        self.add_css_class("dock-preview-button")
        self.add_css_class("dock-preview-audio")
        self.connect("clicked", lambda _b: on_click())
        self._state = None

    def show_state(self, playing: bool, muted: bool) -> None:
        if self._state == (playing, muted):
            return
        self._state = (playing, muted)
        self.set_visible(playing or muted)
        name = "volume-off" if muted else "volume"
        self._image.set_from_icon_name(f"tabler-{name}-symbolic")
        self.set_tooltip_text("Unmute" if muted else "Mute")
        (self.add_css_class if muted else self.remove_css_class)("muted")


def _connect(widget: Gtk.Widget, view: dict, actions: Actions) -> None:
    """A click goes to the window, the right button opens its menu."""
    widget.set_cursor_from_name("pointer")
    click = Gtk.GestureClick(button=1)
    click.connect("released", lambda *_: actions.focus(view))
    widget.add_controller(click)
    right = Gtk.GestureClick(button=3)
    right.connect("pressed", lambda _g, _n, x, y: actions.menu(widget, x, y, view))
    widget.add_controller(right)


def _picture(
    window: Window, size: Size, texture, cover: bool = False
) -> Tuple[Gtk.Overlay, Thumb]:
    """The picture over the icon of the app, which shows while there is none."""
    thumb = Thumb(size, cover)
    if texture is not None:
        thumb.show_picture(texture)
    under = Gtk.CenterBox(orientation=Gtk.Orientation.VERTICAL)
    under.add_css_class("dock-preview-placeholder")
    under.set_center_widget(_icon(window, min(64, size[1] // 2)))
    overlay = Gtk.Overlay(child=under, overflow=Gtk.Overflow.HIDDEN)
    overlay.add_css_class("dock-preview-frame")
    overlay.add_overlay(thumb)
    overlay.set_measure_overlay(thumb, True)
    return overlay, thumb


class Tile(Gtk.Box):
    """A window as a picture, with its name on it.

    Args:
        note: More about the window, shown after its name.
        cover: The picture fills the tile, whatever its shape.
    """

    def __init__(
        self,
        window: Window,
        size: Size,
        texture,
        actions: Actions,
        front: bool,
        note: Optional[Gtk.Widget] = None,
        cover: bool = False,
    ):
        super().__init__()
        view = window.view
        self.add_css_class("dock-preview-card")
        if front:
            self.add_css_class("front")
        if view.get("frozen"):
            self.add_css_class("frozen")
        overlay, self.thumb = _picture(window, size, texture, cover)
        self.append(overlay)

        bar = Gtk.Box(spacing=7, valign=Gtk.Align.END)
        bar.add_css_class("dock-preview-bar")
        bar.append(_icon(window, 20))
        if size[0] >= NARROW_TILE:
            bar.append(_name(window.title))
            if note is not None:
                bar.append(note)
        else:
            bar.set_halign(Gtk.Align.START)
            self.set_tooltip_text(window.title)
        overlay.add_overlay(bar)

        self.sound = SoundButton(lambda: actions.mute(view))
        self.sound.set_halign(Gtk.Align.START)
        self.sound.set_valign(Gtk.Align.START)
        self.sound.add_css_class("over")
        overlay.add_overlay(self.sound)

        close = _button(
            "tabler-x-symbolic",
            "dock-preview-close",
            "Close",
            lambda: actions.close(view),
        )
        close.add_css_class("over")
        close.set_halign(Gtk.Align.END)
        close.set_valign(Gtk.Align.START)
        close.set_visible(False)
        overlay.add_overlay(close)

        def pointed(inside: bool) -> None:
            close.set_visible(inside)
            actions.peek(view, inside)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: pointed(True))
        motion.connect("leave", lambda *_: pointed(False))
        self.add_controller(motion)
        _connect(self, view, actions)


class _Tab(Gtk.Box):
    """A tab; the open one takes the room that is left."""

    def __init__(self, window: Window, actions: Actions, named: bool):
        super().__init__(spacing=7)
        self.window = window
        self._named = named
        self.add_css_class("dock-preview-tab")
        icon = _icon(window, 20)
        self.append(icon)
        self._icon = icon
        self._title = _name(window.title)
        self.append(self._title)
        self.sound = SoundButton(lambda: actions.mute(window.view))
        self.sound.connect("notify::visible", lambda *_: self._set_width())
        self.append(self.sound)
        self.close = _button(
            "tabler-x-symbolic",
            "dock-preview-close",
            "Close",
            lambda: actions.close(window.view),
        )
        self.append(self.close)
        self._open = False
        _connect(self, window.view, actions)

    def _set_width(self) -> None:
        width = TAB_NAMED if self._named else TAB_ICON
        if self._open:
            width = TAB_FRONT
        elif self.sound.get_visible():
            width += BUTTON_ROOM
        self.set_size_request(width, -1)

    def show_open(self, is_open: bool, pointed: bool) -> None:
        (self.add_css_class if is_open else self.remove_css_class)("open")
        self.set_hexpand(is_open)
        self._title.set_visible(is_open or self._named)
        self.close.set_visible(is_open and pointed)
        alone = not (is_open or self._named)
        self._icon.set_hexpand(alone)
        self._open = is_open
        self._set_width()


class TabbedBox(Gtk.Box):
    """A container with tabs: the tabs, and the picture of one of them.

    Args:
        front: Id of the window whose tab is in front in the container.
        opened: Id of the window to show first.
        on_open: Called with the id of a window when its tab is pointed at.
    """

    def __init__(
        self,
        windows: List[Window],
        size: Size,
        textures: dict,
        actions: Actions,
        front,
        opened,
        on_open: Callable[[object], None],
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._actions = actions
        self._on_open = on_open
        self._pointed = False
        self.opened = None
        self.tabs = {}
        self.thumbs = {}
        strip = Gtk.Box(spacing=4)
        strip.set_size_request(max(size[0], strip_width(len(windows))), -1)
        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(110)
        self._stack.set_halign(Gtk.Align.CENTER)
        for window in windows:
            view_id = window.view.get("id")
            tab = _Tab(window, actions, len(windows) <= NAMED_TABS)
            if view_id == front:
                tab.add_css_class("front")
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", lambda *_a, i=view_id: self.open_tab(i))
            tab.add_controller(motion)
            strip.append(tab)
            page, thumb = _picture(window, size, textures.get(view_id))
            if window.view.get("frozen"):
                page.add_css_class("frozen")
            _connect(page, window.view, actions)
            self._stack.add_named(page, str(view_id))
            self.tabs[view_id] = tab
            self.thumbs[view_id] = thumb
        self.append(strip)
        self.append(self._stack)
        self.open_tab(opened if opened in self.tabs else windows[0].view.get("id"))

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: self._point(True))
        motion.connect("leave", lambda *_: self._point(False))
        self.add_controller(motion)

    def _point(self, inside: bool) -> None:
        self._pointed = inside
        self._show_tabs()
        self._actions.peek(self.tabs[self.opened].window.view, inside)

    def _show_tabs(self) -> None:
        for view_id, tab in self.tabs.items():
            tab.show_open(view_id == self.opened, self._pointed)

    def open_tab(self, view_id) -> None:
        if view_id == self.opened:
            return
        self.opened = view_id
        self._show_tabs()
        self._stack.set_visible_child_name(str(view_id))
        if self._pointed:
            self._actions.peek(self.tabs[view_id].window.view, True)
        self._on_open(view_id)


class TiledBox(Gtk.Fixed):
    """A container with its windows side by side, each at its place."""

    def __init__(self, size: Size, tiles: Iterable[Tuple[Tile, int, int]]):
        super().__init__()
        self.set_size_request(*size)
        self.set_overflow(Gtk.Overflow.VISIBLE)  # for the outlines
        for tile, x, y in tiles:
            self.put(tile, x, y)
