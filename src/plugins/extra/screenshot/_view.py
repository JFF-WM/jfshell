"""The popover of the screenshot tool. One click on what to take takes it."""

import os
from typing import Any, Callable, Dict, List, Sequence

from gi.repository import Gdk, Gtk, Pango  # pyright: ignore

from src.plugins.extra.screen_recorder._windows import WindowCard
from src.shared.i18n import tr
from src.shared.monitor_layout import monitor_rects

from ._model import AFTER

WIDTH = 384
MONITORS_HEIGHT = 112
WINDOWS_PER_ROW = 3
PICTURE = (112, 66)
RECENTS = 3


def _label(text: str = "", css: str = "", xalign: float = 0) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=xalign)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    if css:
        label.add_css_class(css)
    return label


def _picture(height: int) -> Any:
    """A box with a picture that fills it, and the picture."""
    size = Gtk.Box()
    size.set_size_request(-1, height)
    picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
    overlay = Gtk.Overlay(child=size, overflow=Gtk.Overflow.HIDDEN)
    overlay.add_css_class("shot-picture")
    overlay.add_overlay(picture)
    return overlay, picture


def _clear(box: Any) -> None:
    while child := box.get_first_child():
        box.remove(child)


class ScreenshotView(Gtk.Box):
    """What the user asks for goes to ``on_action(name, value)``: ``area``, ``screen``
    with the name of a monitor, ``window`` with a WindowCard, ``open`` with the path of
    a picture, ``folder``, ``pointer``, ``delay`` and ``after``."""

    def __init__(
        self,
        on_action: Callable[..., None],
        add_cursor: Callable[[Gtk.Widget], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("shot")
        self.set_size_request(WIDTH, -1)
        self._on_action = on_action
        self._add_cursor = add_cursor
        self.window_pictures: Dict[str, Gtk.Picture] = {}

        self.append(self._build_area())
        self.screens_title = _label(tr("Screens"), "shot-dim")
        self.append(self.screens_title)
        self.monitors = Gtk.Fixed(halign=Gtk.Align.CENTER)
        self.monitors.set_size_request(WIDTH, MONITORS_HEIGHT)
        self.append(self.monitors)
        self.windows_title = _label(tr("Windows"), "shot-dim")
        self.append(self.windows_title)
        self.windows = Gtk.Grid(column_spacing=6, row_spacing=6)
        self.windows.set_column_homogeneous(True)
        self.scroll = Gtk.ScrolledWindow(child=self.windows)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.set_max_content_height(206)
        self.append(self.scroll)
        self.append(self._build_chips())
        self.append(self._build_recents())

    def _button(self, child: Any, css: str, run, tooltip: str = "") -> Gtk.Button:
        button = Gtk.Button(child=child)
        button.add_css_class(css)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: run())
        self._add_cursor(button)
        return button

    def _build_area(self) -> Gtk.Widget:
        line = Gtk.Box(spacing=14)
        icon = Gtk.Image(icon_name="tabler-screenshot-symbolic", pixel_size=30)
        line.append(icon)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=1)
        words.set_valign(Gtk.Align.CENTER)
        words.append(_label(tr("Choose an area"), "shot-strong"))
        words.append(
            _label(tr("Drag over the screen, or click a window"), "shot-small")
        )
        line.append(words)
        self.keys = _label("", "shot-keys")
        self.keys.set_valign(Gtk.Align.CENTER)
        self.keys.set_visible(False)
        line.append(self.keys)
        self.area_button = self._button(
            line, "shot-area", lambda: self._on_action("area")
        )
        return self.area_button

    def _build_chips(self) -> Gtk.Widget:
        chips = Gtk.Box(spacing=6)
        self.chips = {}
        for name, tooltip in (
            ("pointer", tr("Whether the pointer is in the picture")),
            ("delay", tr("Time to get ready: click for the next one")),
            ("after", tr("What happens with the picture: click for the next one")),
        ):
            chip = self._button(
                _label("", xalign=0.5),
                "shot-chip",
                lambda name=name: self._on_action(name),
                tooltip,
            )
            chip.set_hexpand(True)
            self.chips[name] = chip
            chips.append(chip)
        return chips

    def _build_recents(self) -> Gtk.Widget:
        self.recents = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        head = Gtk.Box()
        title = _label(tr("Last screenshots"), "shot-dim")
        title.set_hexpand(True)
        head.append(title)
        head.append(
            self._button(
                _label(tr("Open folder")),
                "shot-link",
                lambda: self._on_action("folder"),
            )
        )
        self.recents.append(head)
        self.recent_row = Gtk.Box(spacing=8, homogeneous=True)
        self.recents.append(self.recent_row)
        self.recents.set_visible(False)
        return self.recents

    # What it shows

    def show_shortcut(self, shortcut: str) -> None:
        self.keys.set_label(shortcut)
        self.keys.set_visible(bool(shortcut))

    def show_targets(
        self,
        outputs: Sequence[Dict[str, Any]],
        pictures: Dict[str, Gdk.Texture],
        windows: List[WindowCard],
    ) -> None:
        """What there is to take now."""
        _clear(self.monitors)
        rects = monitor_rects(outputs, WIDTH, MONITORS_HEIGHT)
        for name, (x, y, width, height) in rects.items():
            overlay, picture = _picture(height)
            picture.set_paintable(pictures.get(name))
            words = _label(name, "shot-name")
            words.set_halign(Gtk.Align.START)
            words.set_valign(Gtk.Align.END)
            overlay.add_overlay(words)
            button = self._button(
                overlay,
                "shot-target",
                lambda name=name: self._on_action("screen", name),
                tr("Take {name}", name=name),
            )
            button.set_size_request(width, height)
            self.monitors.put(button, x, y)
        self.screens_title.set_visible(bool(rects))
        self.monitors.set_visible(bool(rects))

        _clear(self.windows)
        self.window_pictures = {}
        for index, card in enumerate(windows):
            overlay, picture = _picture(PICTURE[1])
            self.window_pictures[card.id] = picture
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            content.append(overlay)
            name = _label(card.name, "shot-small", 0.5)
            name.set_max_width_chars(1)
            name.set_hexpand(True)
            content.append(name)
            button = self._button(
                content,
                "shot-window",
                lambda card=card: self._on_action("window", card),
                card.title or card.name,
            )
            self.windows.attach(
                button, index % WINDOWS_PER_ROW, index // WINDOWS_PER_ROW, 1, 1
            )
        self.windows_title.set_visible(bool(windows))
        self.scroll.set_visible(bool(windows))

    def set_window_picture(self, window: str, texture: Gdk.Texture) -> None:
        if window in self.window_pictures:
            self.window_pictures[window].set_paintable(texture)

    def show_options(self, pointer: bool, delay: int, after: str) -> None:
        for name, words, on in (
            ("pointer", tr("Pointer") if pointer else tr("No pointer"), pointer),
            ("delay", f"{delay} s" if delay else tr("No wait"), bool(delay)),
            ("after", AFTER.get(after, after), False),
        ):
            chip = self.chips[name]
            chip.get_child().set_label(words)
            (chip.add_css_class if on else chip.remove_css_class)("on")

    def show_recents(self, recents: Dict[str, Gdk.Texture]) -> None:
        _clear(self.recent_row)
        for path, texture in recents.items():
            overlay, picture = _picture(PICTURE[1])
            picture.set_paintable(texture)
            self.recent_row.append(
                self._button(
                    overlay,
                    "shot-target",
                    lambda path=path: self._on_action("open", path),
                    os.path.basename(path),
                )
            )
        for _ in range(len(recents), RECENTS):
            self.recent_row.append(Gtk.Box())
        self.recents.set_visible(bool(recents))
