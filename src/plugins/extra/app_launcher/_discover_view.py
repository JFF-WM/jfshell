"""Flathub in the launcher: the shelf of the home page and the Discover page."""

import os
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gdk, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from ._discover import DEFAULT_COLOUR, LISTS

SHELF_SHOWN = 10
SPOTLIGHTS = 2
SHOWN = 24
CARD_WIDTH = 186
SLIDE_MS = 260


def _label(text: str, css: str) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.add_css_class(css)
    return label


def _clear(box: Gtk.Widget) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def app_icon(hit: Dict, pixels: int) -> Gtk.Image:
    path = hit.get("_local_icon")
    if path and os.path.exists(path):
        image = Gtk.Image.new_from_file(path)
    else:
        image = Gtk.Image.new_from_icon_name("tabler-apps-symbolic")
    image.set_pixel_size(pixels)
    return image


class Colours:
    """Gives widgets the colour of an icon, through one style sheet."""

    def __init__(self):
        self._names: set = set()
        self._provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._provider,
            Gtk.STYLE_PROVIDER_PRIORITY_USER + 1,
        )

    def paint(self, widget: Gtk.Widget, colour: str) -> None:
        name = colour.lstrip("#")
        widget.add_css_class(f"flathub-{name}")
        if name in self._names:
            return
        self._names.add(name)
        self._provider.load_from_string(
            "\n".join(
                f".launcher button.launcher-spotlight.flathub-{n} {{ background-image:"
                f" linear-gradient(135deg, #{n}, shade(#{n}, 0.62)); }}\n"
                f".launcher button.launcher-card.flathub-{n} {{ background-color:"
                f" alpha(shade(#{n}, 1.25), 0.34); }}\n"
                f".launcher button.launcher-card.flathub-{n}:hover {{ background-color:"
                f" alpha(shade(#{n}, 1.25), 0.6); }}"
                for n in sorted(self._names)
            )
        )


def app_card(hit: Dict, colours: Colours, on_click, add_cursor) -> Gtk.Button:
    """Icon, name and summary, on a hint of the colour of the icon."""
    name = _label(hit["name"], "launcher-name")
    title = Gtk.Box(spacing=5)
    title.append(name)
    if hit.get("verified"):
        mark = Gtk.Image(icon_name="tabler-rosette-discount-check-symbolic", pixel_size=14)
        mark.add_css_class("launcher-verified")
        title.append(mark)
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    texts.set_valign(Gtk.Align.CENTER)
    texts.set_hexpand(True)
    texts.append(title)
    texts.append(_label(hit["summary"], "launcher-note"))
    line = Gtk.Box(spacing=12)
    line.append(app_icon(hit, 42))
    line.append(texts)
    card = Gtk.Button(child=line, tooltip_text=f"{hit['name']}\n{hit['summary']}".strip())
    card.add_css_class("launcher-card")
    colours.paint(card, hit.get("colour") or DEFAULT_COLOUR)
    card.connect("clicked", lambda *_: on_click(hit))
    add_cursor(card)
    return card


def spotlight(hit: Dict, colours: Colours, on_click, add_cursor) -> Gtk.Button:
    """A large card in the colour of the icon, with the icon again as a big shape."""
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    texts.add_css_class("launcher-spotlight-texts")
    icon = app_icon(hit, 60)
    icon.set_halign(Gtk.Align.START)
    texts.append(icon)
    name = _label(hit["name"], "launcher-spotlight-name")
    name.set_vexpand(True)
    name.set_valign(Gtk.Align.END)
    texts.append(name)
    texts.append(_label(hit["summary"], "launcher-spotlight-note"))
    shape = app_icon(hit, 190)
    shape.add_css_class("launcher-spotlight-shape")
    shape.set_can_target(False)
    # Taken out of the size of the card: it is cut off at its corner.
    behind = Gtk.Fixed(halign=Gtk.Align.END, valign=Gtk.Align.START)
    behind.set_size_request(140, 10)
    behind.put(shape, 0, -44)
    overlay = Gtk.Overlay(child=Gtk.Box())
    overlay.add_overlay(behind)
    overlay.add_overlay(texts)
    overlay.set_measure_overlay(texts, True)
    card = Gtk.Button(child=overlay, tooltip_text=hit["summary"])
    card.add_css_class("launcher-spotlight")
    card.set_overflow(Gtk.Overflow.HIDDEN)
    colours.paint(card, hit.get("colour") or DEFAULT_COLOUR)
    card.connect("clicked", lambda *_: on_click(hit))
    add_cursor(card)
    return card


class Shelf(Gtk.Box):
    """One row of trending apps for the home page, hidden while there are none."""

    def __init__(self, colours, on_open, on_all, button):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._colours, self._on_open, self._button = colours, on_open, button
        self._shown: Any = None
        self._slide: Optional[Adw.TimedAnimation] = None

        flame = Gtk.Image(icon_name="tabler-flame-symbolic", pixel_size=18)
        flame.add_css_class("launcher-flame")
        title = _label(tr("Trending on Flathub"), "launcher-heading")
        title.set_hexpand(True)
        heading = Gtk.Box(spacing=6)
        heading.append(flame)
        heading.append(title)
        self._arrows = []
        for icon, step, tip in (("left", -1, tr("Previous")), ("right", 1, tr("Next"))):
            arrow = button(
                f"tabler-chevron-{icon}-symbolic",
                "launcher-icon-button",
                lambda step=step: self.slide(step),
                tip,
            )
            self._arrows.append(arrow)
            heading.append(arrow)
        heading.append(button(tr("See all"), "launcher-link", on_all))
        self.append(heading)

        self._cards = Gtk.Box(spacing=8)
        self._scroll = Gtk.ScrolledWindow(child=self._cards)
        # External: it moves, without a bar over the cards
        self._scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        wheel = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL
            | Gtk.EventControllerScrollFlags.DISCRETE
        )
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", lambda _c, _dx, dy: self.slide(1 if dy > 0 else -1))
        self._scroll.add_controller(wheel)
        position = self._scroll.get_hadjustment()
        position.connect("value-changed", self._on_moved)
        position.connect("changed", self._on_moved)
        self.append(self._scroll)
        self.set_visible(False)

    def show_hits(self, hits: List[Dict]) -> None:
        hits = hits[:SHELF_SHOWN]
        if hits != self._shown:
            self._shown = hits
            _clear(self._cards)
            for hit in hits:
                card = app_card(
                    hit, self._colours, self._on_open, lambda w: w.set_cursor_from_name("pointer")
                )
                card.set_size_request(CARD_WIDTH, -1)
                self._cards.append(card)
        self.set_visible(bool(hits))

    def rewind(self) -> None:
        if self._slide is not None:
            self._slide.pause()
        self._scroll.get_hadjustment().set_value(0)

    def slide(self, step: int) -> bool:
        """Two cards on or back, stopping at the start of a card."""
        position = self._scroll.get_hadjustment()
        size = max(position.get_page_size(), 1)
        last = max(position.get_upper() - size, 0)
        card = max(self._cards.get_first_child().get_width(), CARD_WIDTH) + 8
        running = self._slide and self._slide.get_state() == Adw.AnimationState.PLAYING
        now = self._slide.get_value_to() if running else position.get_value()
        goal = min(max((round(now / card) + 2 * step) * card, 0), last)
        self._slide = Adw.TimedAnimation.new(
            self._scroll,
            position.get_value(),
            goal,
            SLIDE_MS,
            Adw.CallbackAnimationTarget.new(position.set_value),
        )
        self._slide.play()
        return True

    def _on_moved(self, position) -> None:
        value = position.get_value()
        last = position.get_upper() - position.get_page_size()
        for arrow, on in zip(self._arrows, (value > 1, value < last - 1)):
            arrow.set_sensitive(on)


class DiscoverPage(Gtk.Box):
    """
    Args:
        colours: The colours of the cards.
        on_open: Called with the app that was clicked.
        on_list: Called with the name of the list to show, for ``show_hits``.
        button: Makes a button of the launcher.
        on_website: Opens the site of Flathub, None when that is not possible.
    """

    def __init__(
        self,
        colours: Colours,
        on_open: Callable[[Dict], None],
        on_list: Callable[[str], None],
        button: Callable[..., Gtk.Button],
        on_website: Optional[Callable[[], None]],
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._colours, self._on_open, self._on_list = colours, on_open, on_list
        self._button = button
        self._drawn: Dict[str, Any] = {}
        self._first: List[str] = []  # app ids of the large cards
        self.list = LISTS[0][0]

        self._spotlights = Gtk.Box(spacing=10, homogeneous=True, visible=False)
        self.append(self._spotlights)
        tabs = Gtk.Box(homogeneous=True, hexpand=True)
        tabs.add_css_class("launcher-tabs")
        self._tabs = {}
        group = None
        for name, title in LISTS:
            tab = Gtk.ToggleButton(label=title, active=name == self.list, group=group)
            group = group or tab
            tab.connect("toggled", self._on_tab, name)
            tab.set_cursor_from_name("pointer")
            self._tabs[name] = tab
            tabs.append(tab)
        line = Gtk.Box(spacing=8)
        line.append(tabs)
        if on_website is not None:
            line.append(
                button(
                    "tabler-external-link-symbolic",
                    "launcher-icon-button",
                    on_website,
                    tr("Flathub website"),
                )
            )
        self.append(line)
        self._grid = Gtk.Grid(row_spacing=8, column_spacing=8, column_homogeneous=True)
        self.append(self._grid)
        self._status = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        self._status.set_margin_top(24)
        self.append(self._status)
        self.show_status(tr("Loading from Flathub…"))

    def start(self) -> None:
        """The page is opened: the lists it needs."""
        self._on_list(LISTS[0][0])  # the large cards
        if self.list != LISTS[0][0]:
            self._on_list(self.list)

    def _on_tab(self, tab, name) -> None:
        if tab.get_active() and name != self.list:
            self.list = name
            _clear(self._grid)
            self._drawn.pop("grid", None)
            self.show_status(tr("Loading from Flathub…"))
            self._on_list(name)

    def show_status(self, text: str, again: bool = False) -> None:
        _clear(self._status)
        self._status.set_visible(bool(text))
        if text:
            label = _label(text, "launcher-note")
            self._status.append(label)
        if again:
            self._status.append(
                self._button(tr("Try again"), "launcher-pill", lambda: self.start())
            )

    def show_hits(self, name: str, hits: Optional[List[Dict]]) -> None:
        """The apps of a list, None when Flathub did not answer."""
        if name == LISTS[0][0] and hits:
            first = hits[:SPOTLIGHTS]
            self._first = [hit["app_id"] for hit in first]
            if self._drawn.get("first") != first:
                self._drawn["first"] = first
                _clear(self._spotlights)
                for hit in first:
                    self._spotlights.append(self._make(spotlight, hit))
                self._spotlights.set_visible(True)
        if name != self.list:
            return
        if hits is None:
            if not self._drawn.get("grid"):
                self.show_status(tr("Could not reach Flathub."), again=True)
            return
        rest = [hit for hit in hits if hit["app_id"] not in self._first][:SHOWN]
        self.show_status("" if rest else tr("Nothing new here: you have them all."))
        if self._drawn.get("grid") == rest:
            return
        self._drawn["grid"] = rest
        _clear(self._grid)
        for index, hit in enumerate(rest):
            self._grid.attach(self._make(app_card, hit), index % 2, index // 2, 1, 1)
        if len(rest) == 1:
            self._grid.attach(Gtk.Box(), 1, 0, 1, 1)

    def _make(self, kind, hit):
        return kind(
            hit, self._colours, self._on_open, lambda w: w.set_cursor_from_name("pointer")
        )
