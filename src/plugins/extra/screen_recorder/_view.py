"""The popover of the screen recorder: choosing, counting down and recording."""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from gi.repository import Gdk, GLib, Gtk, Pango  # pyright: ignore

from src.shared.i18n import tr
from src.shared.monitor_layout import monitor_rects

from . import _stage as stage
from ._audio import Choice
from ._recents import Recent
from ._windows import WindowCard

SCREEN, WINDOW, REGION = "screen", "window", "region"
MODES = (
    (SCREEN, tr("Screen"), "tabler-device-desktop-symbolic"),
    (WINDOW, tr("Window"), "tabler-app-window-symbolic"),
    (REGION, tr("Region"), "tabler-select-all-symbolic"),
)
COMPUTER, MICROPHONE = "computer", "microphone"
SOUNDS = (
    (
        COMPUTER,
        tr("Computer sound"),
        "tabler-volume-symbolic",
        "tabler-volume-off-symbolic",
    ),
    (
        MICROPHONE,
        tr("Microphone"),
        "tabler-microphone-symbolic",
        "tabler-microphone-off-symbolic",
    ),
)
WIDTH = 384
STAGE_WIDTH = WIDTH - 28
STAGE_HEIGHT = 124
WINDOWS_PER_ROW = 3
PICTURE = (106, 62)


@dataclass
class Options:
    """What the popover keeps from one recording to the next."""

    fps: int = 30
    crf: int = 23
    cursor: bool = False
    countdown: int = 0


def _label(text: str = "", css: str = "", xalign: float = 0) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=xalign)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    if css:
        label.add_css_class(css)
    return label


def _box(vertical: bool = False, spacing: int = 0, css: str = "") -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    box = Gtk.Box(orientation=orientation, spacing=spacing)
    if css:
        box.add_css_class(css)
    return box


def _clear(box: Any) -> None:
    while child := box.get_first_child():
        box.remove(child)


def _mark(widget: Gtk.Widget, css: str, on: bool) -> None:
    (widget.add_css_class if on else widget.remove_css_class)(css)


class SoundRow(Gtk.Box):
    """One source: a round button that switches it, what it is, and how loud."""

    def __init__(self, title: str, icons: Tuple[str, str], on_changed, add_cursor):
        super().__init__(spacing=10)
        self.add_css_class("recorder-card")
        self.title, self.icons = title, icons
        self.on = False
        self.choices: List[Choice] = []
        self._on_changed = on_changed
        self._filling = False

        self.button = Gtk.Button()
        self.button.add_css_class("recorder-round")
        self.button.set_valign(Gtk.Align.CENTER)
        self.button.connect("clicked", lambda *_: self.switch(not self.on))
        add_cursor(self.button)
        self.append(self.button)

        middle = _box(vertical=True, spacing=5)
        middle.set_hexpand(True)
        middle.set_valign(Gtk.Align.CENTER)
        self.names = Gtk.StringList.new([])
        self.dropdown = Gtk.DropDown.new(self.names, None)
        self.dropdown.set_factory(self._factory())
        self.dropdown.connect("notify::selected", lambda *_: self._picked())
        self.off = _label(title, "recorder-strong")
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("recorder-level")
        middle.append(self.off)
        middle.append(self.dropdown)
        middle.append(self.bar)
        self.append(middle)
        self._show()

    @staticmethod
    def _factory() -> Gtk.SignalListItemFactory:
        """Long names are cut, so one can't widen the popover."""
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, item):
            label = _label()
            label.set_max_width_chars(30)
            item.set_child(label)

        def bind(_factory, item):
            text = item.get_item().get_string()
            item.get_child().set_label(text)
            item.get_child().set_tooltip_text(text)

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        return factory

    @property
    def picked(self) -> Optional[str]:
        """The audio choice of the list, on or off."""
        index = self.dropdown.get_selected()
        return self.choices[index][1] if index < len(self.choices) else None

    @property
    def token(self) -> Optional[str]:
        """The audio choice to record, None while it is off."""
        return self.picked if self.on else None

    def fill(self, choices: List[Choice], wanted: Optional[str]) -> None:
        """Lists the choices and picks ``wanted``, else the first."""
        self._filling = True
        self.choices = choices
        self.names.splice(0, self.names.get_n_items(), [name for name, _ in choices])
        tokens = [token for _, token in choices]
        self.dropdown.set_selected(tokens.index(wanted) if wanted in tokens else 0)
        self._filling = False
        if not choices:
            self.on = False
        self._show()

    def switch(self, on: bool) -> None:
        self.on = on and bool(self.choices)
        self._show()
        self._on_changed()

    def _picked(self) -> None:
        if not self._filling:
            self._on_changed()

    def _show(self) -> None:
        self.button.set_icon_name(self.icons[0 if self.on else 1])
        _mark(self.button, "on", self.on)
        self.button.set_tooltip_text(
            f"{self.title}: "
            + (tr("on, click to leave it out") if self.on else tr("off"))
        )
        self.off.set_label(
            self.title if self.choices else tr("{title}: none found", title=self.title)
        )
        self.off.set_visible(not self.on)
        self.dropdown.set_visible(self.on)
        self.bar.set_visible(self.on)
        if not self.on:
            self.bar.set_fraction(0)


class RecorderView(Gtk.Stack):
    """The pages. What the user asks for goes to ``on_action(name)``: ``record``,
    ``cancel``, ``pause``, ``stop``, ``discard``, ``folder``, ``sources``, ``mode``,
    ``options``, and ``play`` with the path of a recording."""

    def __init__(
        self,
        on_action: Callable[..., None],
        add_cursor: Callable[[Gtk.Widget], None],
        region_problem: str = "",
    ) -> None:
        super().__init__()
        self.add_css_class("recorder")
        self.set_vhomogeneous(False)
        self.set_size_request(WIDTH, -1)
        self._on_action = on_action
        self._add_cursor = add_cursor
        self.mode = SCREEN
        self.output: Optional[str] = None
        self.window: Optional[WindowCard] = None
        self.outputs: List[Dict[str, Any]] = []
        self.windows: List[WindowCard] = []
        self.options = Options()
        self.add_named(self._build_setup(region_problem), "setup")
        self.add_named(self._build_countdown(), "countdown")
        self.add_named(self._build_recording(), "recording")

    # ---- Pieces ----------------------------------------------------------

    def _button(self, child: Any, css: str, on_click, tooltip: str = "") -> Gtk.Button:
        button = Gtk.Button()
        if isinstance(child, str) and child.endswith("-symbolic"):
            button.set_icon_name(child)
        elif isinstance(child, str):
            button.set_label(child)
        else:
            button.set_child(child)
        for name in css.split():
            button.add_css_class(name)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        self._add_cursor(button)
        return button

    def _icon_button(self, icon: str, text: str, css: str, on_click) -> Gtk.Button:
        line = _box(spacing=8)
        line.set_halign(Gtk.Align.CENTER)
        line.append(Gtk.Image.new_from_icon_name(icon))
        line.append(_label(text))
        return self._button(line, css, on_click)

    # ---- Choosing --------------------------------------------------------

    def _build_setup(self, region_problem: str) -> Gtk.Widget:
        page = _box(vertical=True, spacing=10)
        switcher = _box(spacing=4, css="recorder-modes")
        switcher.set_homogeneous(True)
        self.mode_buttons = {}
        for mode, title, icon in MODES:
            button = self._icon_button(
                icon, title, "recorder-mode", lambda mode=mode: self.set_mode(mode)
            )
            self.mode_buttons[mode] = button
            switcher.append(button)
        if region_problem:
            self.mode_buttons[REGION].set_sensitive(False)
            self.mode_buttons[REGION].set_tooltip_text(region_problem)
        page.append(switcher)

        self.stages = Gtk.Stack(vhomogeneous=False)
        self.stages.add_css_class("recorder-stage")
        self.stages.add_named(self._build_monitors(), SCREEN)
        self.stages.add_named(self._build_windows(), WINDOW)
        self.stages.add_named(self._build_region(), REGION)
        page.append(self.stages)

        self.sounds: Dict[str, SoundRow] = {}
        for name, title, icon_on, icon_off in SOUNDS:
            row = SoundRow(
                title,
                (icon_on, icon_off),
                lambda: self._on_action("sources"),
                self._add_cursor,
            )
            self.sounds[name] = row
            page.append(row)

        chips = _box(spacing=6)
        self.chips = {}
        for name, tooltip in (
            ("fps", tr("Frame rate: click for the next one")),
            ("crf", tr("Quality: click for the next one")),
            ("cursor", tr("Whether the pointer is in the video")),
            ("countdown", tr("Countdown before the recording: click for the next one")),
        ):
            chip = self._button(
                "", "recorder-chip", lambda name=name: self._change(name), tooltip
            )
            chip.set_hexpand(True)
            self.chips[name] = chip
            chips.append(chip)
        page.append(chips)

        line = _box(spacing=10)
        line.set_halign(Gtk.Align.CENTER)
        line.append(Gtk.Image.new_from_icon_name("tabler-player-record-symbolic"))
        self.record_text = _label("", "recorder-strong")
        self.record_text.set_max_width_chars(30)
        line.append(self.record_text)
        self.record_button = self._button(
            line, "recorder-go", lambda: self._on_action("record")
        )
        page.append(self.record_button)

        self.recents = _box(vertical=True, spacing=6)
        head = _box()
        title = _label(tr("Last recordings"), "recorder-dim")
        title.set_hexpand(True)
        head.append(title)
        head.append(
            self._button(
                tr("Open folder"), "recorder-link", lambda: self._on_action("folder")
            )
        )
        self.recents.append(head)
        self.recent_row = _box(spacing=8)
        self.recent_row.set_homogeneous(True)
        self.recents.append(self.recent_row)
        self.recents.set_visible(False)
        page.append(self.recents)
        return page

    def _build_monitors(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=6)
        self.monitor_area = Gtk.Fixed()
        self.monitor_area.set_size_request(STAGE_WIDTH, STAGE_HEIGHT)
        self.monitor_area.set_halign(Gtk.Align.CENTER)
        page.append(self.monitor_area)
        self.monitor_buttons: Dict[str, Gtk.Button] = {}
        self.all_button = self._button(
            tr("All monitors"), "recorder-chip", lambda: self._pick_output(None)
        )
        self.all_button.set_halign(Gtk.Align.CENTER)
        page.append(self.all_button)
        return page

    def _build_windows(self) -> Gtk.Widget:
        self.window_grid = Gtk.Grid(column_spacing=6, row_spacing=6)
        self.window_grid.set_column_homogeneous(True)
        self.window_scroll = Gtk.ScrolledWindow()
        self.window_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.window_scroll.set_propagate_natural_height(True)
        self.window_scroll.set_max_content_height(190)
        self.window_scroll.set_child(self.window_grid)
        self.window_buttons: Dict[str, Gtk.Button] = {}
        self.window_pictures: Dict[str, Gtk.Picture] = {}
        return self.window_scroll

    def _build_region(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=8)
        page.set_size_request(-1, STAGE_HEIGHT)
        page.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name("tabler-select-all-symbolic")
        icon.set_pixel_size(34)
        icon.set_vexpand(True)
        icon.set_valign(Gtk.Align.END)
        page.append(icon)
        text = _label(tr("Drag over the screen to choose the area"), "", 0.5)
        page.append(text)
        hint = _label(tr("Esc cancels"), "recorder-dim", 0.5)
        hint.set_vexpand(True)
        hint.set_valign(Gtk.Align.START)
        page.append(hint)
        return page

    def show_setup(
        self,
        outputs: Sequence[Dict[str, Any]],
        windows: List[WindowCard],
        options: Options,
    ) -> None:
        """The page to choose on, for what is on the screen now."""
        self.outputs, self.windows, self.options = list(outputs), windows, options
        names = [o.get("name") for o in outputs]
        if self.output not in names:
            self.output = None
        self.window = windows[0] if windows else None
        self._fill_monitors()
        self._fill_windows()
        self._refresh_chips()
        self.set_mode(self.mode)
        self.set_visible_child_name("setup")

    def _fill_monitors(self) -> None:
        _clear(self.monitor_area)
        self.monitor_buttons = {}
        sizes = {o.get("name"): o.get("geometry") or {} for o in self.outputs}
        rects = monitor_rects(self.outputs, STAGE_WIDTH, STAGE_HEIGHT)
        for name, (x, y, width, height) in rects.items():
            words = _box(vertical=True)
            words.set_valign(Gtk.Align.CENTER)
            words.append(_label(name, "recorder-strong", 0.5))
            if height > 44 and width > 86:
                size = f"{sizes[name].get('width')} × {sizes[name].get('height')}"
                words.append(_label(size, "recorder-dim", 0.5))
            button = self._button(
                words, "recorder-monitor", lambda name=name: self._pick_output(name)
            )
            button.set_size_request(width, height)
            self.monitor_area.put(button, x, y)
            self.monitor_buttons[name] = button
        self.all_button.set_visible(len(rects) > 1)

    def _pick_output(self, name: Optional[str]) -> None:
        self.output = name if len(self.monitor_buttons) > 1 else None
        self._refresh()

    def _fill_windows(self) -> None:
        _clear(self.window_grid)
        self.window_buttons, self.window_pictures = {}, {}
        for index, card in enumerate(self.windows):
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_size_request(-1, PICTURE[1])
            picture.set_overflow(Gtk.Overflow.HIDDEN)
            picture.add_css_class("recorder-picture")
            content = _box(vertical=True, spacing=3)
            content.append(picture)
            name = _label(card.name, "", 0.5)
            name.set_max_width_chars(1)
            name.set_hexpand(True)
            content.append(name)
            button = self._button(
                content,
                "recorder-window",
                lambda card=card: self._pick_window(card),
                card.title or card.name,
            )
            self.window_buttons[card.id] = button
            self.window_pictures[card.id] = picture
            self.window_grid.attach(
                button, index % WINDOWS_PER_ROW, index // WINDOWS_PER_ROW, 1, 1
            )
        if not self.windows:
            empty = _label(tr("No open windows"), "recorder-dim", 0.5)
            empty.set_size_request(-1, STAGE_HEIGHT)
            empty.set_hexpand(True)
            self.window_grid.attach(empty, 0, 0, WINDOWS_PER_ROW, 1)

    def set_window_picture(self, window: str, texture: Gdk.Texture) -> None:
        if window in self.window_pictures:
            self.window_pictures[window].set_paintable(texture)

    def _pick_window(self, card: WindowCard) -> None:
        self.window = card
        self._refresh()
        self._on_action("mode")

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.stages.set_visible_child_name(mode)
        self._refresh()
        self._on_action("mode")

    def _refresh(self) -> None:
        """What is chosen is marked, and named on the red button."""
        for mode, button in self.mode_buttons.items():
            _mark(button, "on", mode == self.mode)
        for name, button in self.monitor_buttons.items():
            _mark(button, "on", self.output in (None, name))
        _mark(self.all_button, "on", self.output is None)
        for window, button in self.window_buttons.items():
            _mark(button, "on", self.window is not None and window == self.window.id)
        self.record_text.set_label(
            stage.record_label(
                self.mode,
                self.output,
                len(self.monitor_buttons),
                self.window.name if self.window else None,
            )
        )
        self.record_button.set_sensitive(self.mode != WINDOW or self.window is not None)
        # A window's picture never has the pointer in it.
        self.chips["cursor"].set_sensitive(self.mode != WINDOW)

    def _change(self, name: str) -> None:
        options = self.options
        if name == "fps":
            options.fps = stage.next_choice(stage.FRAME_RATES, options.fps)
        elif name == "crf":
            options.crf = stage.next_quality(options.crf)
        elif name == "cursor":
            options.cursor = not options.cursor
        else:
            options.countdown = stage.next_choice(stage.COUNTDOWNS, options.countdown)
        self._refresh_chips()
        self._on_action("options")

    def _refresh_chips(self) -> None:
        options = self.options
        self.chips["fps"].set_label(f"{options.fps} fps")
        self.chips["crf"].set_label(stage.quality_label(options.crf))
        self.chips["cursor"].set_label(
            tr("Pointer") if options.cursor else tr("No pointer")
        )
        _mark(self.chips["cursor"], "on", options.cursor)
        seconds = options.countdown
        self.chips["countdown"].set_label(f"{seconds} s" if seconds else tr("No wait"))
        _mark(self.chips["countdown"], "on", bool(seconds))

    def show_recents(self, recents: List[Recent]) -> None:
        _clear(self.recent_row)
        for recent in recents:
            overlay = Gtk.Overlay()
            overlay.set_overflow(Gtk.Overflow.HIDDEN)
            overlay.add_css_class("recorder-picture")
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            if recent.picture:
                picture.set_filename(recent.picture)
            # The box gives the size: a picture alone gets as tall as its width asks.
            size = _box()
            size.set_size_request(-1, PICTURE[1])
            overlay.set_child(size)
            overlay.add_overlay(picture)
            if recent.seconds is not None:
                length = _label(stage.time_text(recent.seconds), "recorder-length")
                length.set_halign(Gtk.Align.START)
                length.set_valign(Gtk.Align.END)
                overlay.add_overlay(length)
            name = GLib.path_get_basename(recent.path)
            self.recent_row.append(
                self._button(
                    overlay,
                    "recorder-recent",
                    lambda path=recent.path: self._on_action("play", path),
                    tr("Play {name}", name=name),
                )
            )
        for _ in range(len(recents), 3):
            self.recent_row.append(_box())
        self.recents.set_visible(bool(recents))

    # ---- Counting down ---------------------------------------------------

    def _build_countdown(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=12)
        page.append(_label(tr("Recording starts in"), "recorder-dim", 0.5))
        self.count = _label("", "recorder-count", 0.5)
        page.append(self.count)
        page.append(
            self._button(
                tr("Cancel"), "recorder-plain", lambda: self._on_action("cancel")
            )
        )
        return page

    def show_countdown(self, seconds: int) -> None:
        self.count.set_label(str(seconds))
        self.set_visible_child_name("countdown")

    # ---- Recording -------------------------------------------------------

    def _build_recording(self) -> Gtk.Widget:
        page = _box(vertical=True, spacing=12)
        head = _box(spacing=9)
        self.dot = _box(css="recorder-dot")
        self.dot.set_valign(Gtk.Align.CENTER)
        head.append(self.dot)
        self.recording_title = _label("", "recorder-strong")
        self.recording_title.set_hexpand(True)
        head.append(self.recording_title)
        self.rate = _label("", "recorder-dim")
        head.append(self.rate)
        page.append(head)
        self.time = _label("00:00", "recorder-time", 0.5)
        page.append(self.time)
        self.size = _label("", "recorder-dim", 0.5)
        page.append(self.size)

        self.live: Dict[str, Tuple[Gtk.Widget, Gtk.ProgressBar]] = {}
        for name, title, icon, _off in SOUNDS:
            row = _box(spacing=10, css="recorder-card")
            row.append(Gtk.Image.new_from_icon_name(icon))
            row.append(_label(title))
            bar = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
            bar.add_css_class("recorder-level")
            row.append(bar)
            self.live[name] = (row, bar)
            page.append(row)

        buttons = _box(spacing=8)
        buttons.set_homogeneous(True)
        line = _box(spacing=8)
        line.set_halign(Gtk.Align.CENTER)
        self.pause_icon = Gtk.Image()
        self.pause_text = _label()
        line.append(self.pause_icon)
        line.append(self.pause_text)
        self.pause_button = self._button(
            line, "recorder-plain", lambda: self._on_action("pause")
        )
        buttons.append(self.pause_button)
        self.stop_button = self._icon_button(
            "tabler-player-stop-symbolic",
            tr("Stop"),
            "recorder-go",
            lambda: self._on_action("stop"),
        )
        buttons.append(self.stop_button)
        page.append(buttons)
        self.discard_button = self._button(
            tr("Discard this recording"), "recorder-link", self._discard
        )
        self.discard_button.set_halign(Gtk.Align.CENTER)
        page.append(self.discard_button)
        return page

    def show_recording(self, title: str, fps: int, sounds: Sequence[str]) -> None:
        self.recording_title.set_label(title)
        self.rate.set_label(f"{fps} fps")
        for name, (row, bar) in self.live.items():
            row.set_visible(name in sounds)
            bar.set_fraction(0)
        self.keep_recording()
        self.set_busy(False)
        self.show_progress(0, 0, None, False)
        self.set_visible_child_name("recording")

    def show_progress(
        self, seconds: float, size: float, free: Optional[float], paused: bool
    ) -> None:
        self.time.set_label(stage.time_text(seconds))
        words = [stage.size_text(size)]
        if free is not None:
            words.append(tr("{size_text} free", size_text=stage.size_text(free)))
        self.size.set_label(tr("Paused") if paused else " · ".join(words))
        _mark(self.dot, "paused", paused)
        self.pause_icon.set_from_icon_name(
            "tabler-player-play-symbolic" if paused else "tabler-player-pause-symbolic"
        )
        self.pause_text.set_label(tr("Continue") if paused else tr("Pause"))

    def _discard(self) -> None:
        """The second click deletes it."""
        if self._discarding:
            self._on_action("discard")
            return
        self._discarding = True
        self.discard_button.set_label(tr("Click again to delete it"))
        self.discard_button.add_css_class("danger")

    def keep_recording(self) -> None:
        """Forgets a first click on discard."""
        self._discarding = False
        self.discard_button.set_label(tr("Discard this recording"))
        self.discard_button.remove_css_class("danger")

    def set_busy(self, busy: bool) -> None:
        """The file is being finished: nothing more to press."""
        for button in (self.pause_button, self.stop_button, self.discard_button):
            button.set_sensitive(not busy)

    def show_level(self, name: str, level: float) -> None:
        row = self.sounds[name]
        level = level if row.on else 0.0
        row.bar.set_fraction(level)
        self.live[name][1].set_fraction(level)
