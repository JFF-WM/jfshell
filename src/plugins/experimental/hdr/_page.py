"""The HDR page: the monitors, the modes and the fine tuning."""

from typing import Any, Callable, Dict, List, Mapping, Optional

from gi.repository import GLib, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from ._client import HdrState
from ._looks import MINE, MODES, look_of, mode_of, status_text

SLIDER_DELAY_MS = 180
LIST_HEIGHT = 380

# setting: name, explanation, lowest, highest, step, decimals, unit
SLIDERS = {
    "sdr_white": (
        tr("Desktop brightness"),
        tr("How bright normal windows look"),
        (10, 1000, 1, 0, " nits"),
    ),
    "peak": (
        tr("Highlights"),
        tr("The brightest parts of HDR videos and games"),
        (100, 4000, 10, 0, " nits"),
    ),
    "contrast": (
        tr("Contrast"),
        tr("Higher makes dark parts darker and highlights brighter"),
        (0.5, 2.0, 0.05, 2, ""),
    ),
    "black_level": (
        tr("Shadows"),
        tr("Higher shows more in the dark parts, lower makes them blacker"),
        (-5.0, 5.0, 0.1, 1, " nits"),
    ),
    "saturation": (
        tr("Color strength"),
        tr("0 is grey, 1 is normal"),
        (0.0, 2.0, 0.05, 2, ""),
    ),
    "red": (tr("Red light"), "", (0.5, 1.5, 0.01, 2, "")),
    "green": (tr("Green light"), "", (0.5, 1.5, 0.01, 2, "")),
    "blue": (tr("Blue light"), "", (0.5, 1.5, 0.01, 2, "")),
}
GAINS = ("red", "green", "blue")
TUNING = ("contrast", "black_level", "saturation") + GAINS
# setting: name, then value, text and explanation of each choice
CHOICES = {
    "tone_map": (
        tr("Highlights too bright for the screen"),
        (
            ("knee", tr("Punchy"), tr("Keeps the rest untouched (knee)")),
            ("bt2390", tr("Smooth"), tr("Keeps more detail in them (BT.2390)")),
        ),
    ),
    "gamut_map": (
        tr("Colors the screen can't show"),
        (
            (
                "compress",
                tr("Right tone"),
                tr("Slightly paler, the same tone (compress)"),
            ),
            ("clip", tr("Full strength"), tr("Stronger, the tone may shift (clip)")),
        ),
    ),
}


def _label(text: str = "", css: str = "", wrap: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    if css:
        label.add_css_class(css)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(40)
    else:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


def _box(vertical: bool = False, spacing: int = 0) -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=spacing)


def _mark(widget: Gtk.Widget, css: str, on: bool) -> None:
    (widget.add_css_class if on else widget.remove_css_class)(css)


class HdrPage(Gtk.Stack):
    """
    Args:
        on_action: Called as ``on_action(name, monitor, value)``: ``enable`` (bool),
            ``select``, ``mode`` (its key), ``set`` (setting and value), ``reset``,
            ``copy`` and ``restore`` (bool, no monitor).
        add_cursor: Gives a widget the pointer cursor.
        peak_max: Upper end of the highlights slider, in nits.
        restore: Whether the settings come back when the panel starts.
    """

    def __init__(
        self,
        on_action: Callable[[str, str, Any], None],
        add_cursor: Callable[[Gtk.Widget], None],
        peak_max: int,
        restore: bool,
    ):
        super().__init__()
        self.add_css_class("hdr-page")
        self.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.set_transition_duration(150)
        self._on_action = on_action
        self._add_cursor = add_cursor
        self._peak_max = peak_max
        self._monitor = ""
        self._updating = False
        self._timers: Dict[str, int] = {}
        self._cards: Dict[str, dict] = {}
        self._rows: Dict[str, dict] = {}
        self._choices: Dict[str, dict] = {}
        self._modes: Dict[str, Gtk.Button] = {}
        self.add_named(self._build_main(), "main")
        self.add_named(self._build_tuning(restore), "tuning")

    @property
    def is_moving(self) -> bool:
        """A slider was moved and its value is not sent yet."""
        return bool(self._timers)

    # ---- Building --------------------------------------------------------

    def _button(
        self, child, css: str, on_click: Callable[[], None], tooltip: str = ""
    ) -> Gtk.Button:
        button = Gtk.Button()
        if isinstance(child, str) and child.endswith("-symbolic"):
            child = Gtk.Image.new_from_icon_name(child)
        if isinstance(child, str):
            button.set_label(child)
        else:
            button.set_child(child)
        button.add_css_class(css)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        self._add_cursor(button)
        return button

    def _do(self, action: str) -> Callable[[], None]:
        return lambda: self._on_action(action, self._monitor, None)

    def _build_main(self) -> Gtk.Box:
        page = _box(vertical=True, spacing=10)
        header = _box(spacing=6)
        title = _label("HDR", "hdr-title")
        title.set_hexpand(True)
        header.append(title)
        self.reset = self._button(
            "tabler-arrow-back-up-symbolic",
            "hdr-icon-button",
            self._do("reset"),
            tr("Back to the settings of the jff config file"),
        )
        header.append(self.reset)
        page.append(header)

        self.monitors = Gtk.Grid(row_spacing=8, column_spacing=8)
        self.monitors.set_column_homogeneous(True)
        page.append(self.monitors)
        self.message = _label(tr("Looking for monitors…"), "hdr-message", wrap=True)
        page.append(self.message)

        self.controls = _box(vertical=True, spacing=10)
        modes = _box(spacing=8)
        modes.set_homogeneous(True)
        for key, name, icon, note, _look in MODES:
            modes.append(self._build_mode(key, name, icon, note))
        modes.append(
            self._build_mode(
                MINE, tr("Mine"), "tabler-adjustments-symbolic", tr("Your own settings")
            )
        )
        self.controls.append(modes)
        self.mode_note = _label("", "hdr-note", wrap=True)
        self.controls.append(self.mode_note)
        card = _box(vertical=True, spacing=12)
        card.add_css_class("calendar-card")
        card.append(self._build_slider("sdr_white"))
        peak = self._build_slider("peak")
        self.own_peak = self._button(
            tr("Use the monitor's"),
            "hdr-pill",
            lambda: self._on_action("set", self._monitor, ("peak", None)),
            tr("Go back to the brightness the monitor says it can reach"),
        )
        self.own_peak.set_halign(Gtk.Align.START)
        peak.append(self.own_peak)
        self.peak_row = peak
        card.append(peak)
        self.controls.append(card)

        line = _box(spacing=10)
        line.append(Gtk.Image.new_from_icon_name("tabler-adjustments-symbolic"))
        text = _label(tr("Fine tuning"))
        text.set_hexpand(True)
        line.append(text)
        line.append(_label(tr("Contrast, shadows, color"), "hdr-note"))
        line.append(Gtk.Image.new_from_icon_name("tabler-chevron-right-symbolic"))
        self.controls.append(
            self._button(line, "hdr-line", lambda: self.set_visible_child_name("tuning"))
        )
        self.controls.set_visible(False)
        page.append(self.controls)
        return page

    def _build_mode(self, key: str, name: str, icon: str, note: str) -> Gtk.Button:
        content = _box(vertical=True, spacing=4)
        content.append(Gtk.Image(icon_name=icon, pixel_size=22))
        content.append(Gtk.Label(label=name))
        button = self._button(
            content,
            "hdr-mode",
            lambda: self._on_action("mode", self._monitor, key),
            note,
        )
        self._modes[key] = button
        return button

    def _build_slider(self, key: str) -> Gtk.Box:
        name, note, (low, high, step, decimals, unit) = SLIDERS[key]
        if key == "peak":
            high = self._peak_max
        row = _box(vertical=True, spacing=2)
        top = _box()
        label = _label(name, "hdr-name")
        label.set_hexpand(True)
        value = _label("", "hdr-value")
        top.append(label)
        top.append(value)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        scale.set_draw_value(False)
        scale.add_css_class("hdr-scale")
        scale.connect("value-changed", self._on_moved, key)
        row.append(top)
        row.append(scale)
        if note:
            row.append(_label(note, "hdr-note", wrap=True))
        self._rows[key] = {
            "scale": scale,
            "value": value,
            "decimals": decimals,
            "unit": unit,
        }
        return row

    def _build_choice(self, key: str) -> Gtk.Box:
        name, options = CHOICES[key]
        row = _box(vertical=True, spacing=6)
        row.append(_label(name, "hdr-name"))
        line = _box()
        line.add_css_class("hdr-choices")
        line.set_homogeneous(True)
        self._choices[key] = {}
        for value, text, note in options:
            button = self._button(
                text,
                "hdr-choice",
                lambda value=value: self._on_action("set", self._monitor, (key, value)),
                note,
            )
            line.append(button)
            self._choices[key][value] = button
        row.append(line)
        return row

    def _build_tuning(self, restore: bool) -> Gtk.Box:
        page = _box(vertical=True, spacing=10)
        header = _box(spacing=8)
        header.append(
            self._button(
                "tabler-chevron-left-symbolic",
                "hdr-icon-button",
                lambda: self.set_visible_child_name("main"),
                tr("Back"),
            )
        )
        self.tuning_title = _label(tr("Fine tuning"), "hdr-title")
        self.tuning_title.set_hexpand(True)
        header.append(self.tuning_title)
        header.append(
            self._button(
                "tabler-copy-symbolic",
                "hdr-icon-button",
                self._do("copy"),
                tr("Copy as lines for the jff config file"),
            )
        )
        page.append(header)
        self.tuning_note = _label("", "hdr-note", wrap=True)
        self.tuning_note.set_visible(False)
        page.append(self.tuning_note)

        rows = _box(vertical=True, spacing=10)
        card = _box(vertical=True, spacing=12)
        card.add_css_class("calendar-card")
        for key in TUNING:
            card.append(self._build_slider(key))
        rows.append(card)
        card = _box(vertical=True, spacing=12)
        card.add_css_class("calendar-card")
        for key in CHOICES:
            card.append(self._build_choice(key))
        rows.append(card)
        card = _box(spacing=10)
        card.add_css_class("calendar-card")
        text = _label(tr("Restore when the panel starts"), "hdr-name")
        text.set_hexpand(True)
        card.append(text)
        switch = Gtk.Switch(valign=Gtk.Align.CENTER, active=restore)
        switch.connect(
            "notify::active",
            lambda s, _p: self._on_action("restore", "", s.get_active()),
        )
        card.append(switch)
        rows.append(card)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(LIST_HEIGHT)
        scroller.set_vexpand(True)
        scroller.set_child(rows)
        page.append(scroller)
        return page

    def _build_card(self, name: str) -> dict:
        text = _label(name, "hdr-monitor-name")
        state = _label("", "hdr-note")
        texts = _box(vertical=True)
        texts.append(text)
        texts.append(state)
        select = self._button(
            texts, "hdr-select", lambda: self._on_action("select", name, None)
        )
        select.set_hexpand(True)
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        switch.connect("notify::active", self._on_switch, name)
        card = _box(spacing=8)
        card.add_css_class("calendar-card")
        card.add_css_class("hdr-monitor")
        card.append(select)
        card.append(switch)
        return {"card": card, "select": select, "state": state, "switch": switch}

    # ---- The user --------------------------------------------------------

    def _on_switch(self, switch: Gtk.Switch, _param, name: str) -> None:
        if not self._updating:
            self._on_action("enable", name, switch.get_active())

    def _on_moved(self, scale: Gtk.Scale, key: str) -> None:
        self._show_value(key)
        if self._updating:
            return
        # The three gains are one setting.
        setting = "white_balance" if key in GAINS else key
        if setting in self._timers:
            GLib.source_remove(self._timers[setting])
        self._timers[setting] = GLib.timeout_add(SLIDER_DELAY_MS, self._send, setting)

    def _send(self, setting: str) -> bool:
        del self._timers[setting]

        def value(key: str):
            row = self._rows[key]
            number = round(row["scale"].get_value(), row["decimals"] or None)
            return number

        wanted: Any
        if setting == "white_balance":
            wanted = [value(key) for key in GAINS]
        else:
            wanted = value(setting)
        self._on_action("set", self._monitor, (setting, wanted))
        return False

    def cancel_timers(self) -> None:
        for source in self._timers.values():
            GLib.source_remove(source)
        self._timers.clear()

    # ---- State -----------------------------------------------------------

    def _show_value(self, key: str) -> None:
        row = self._rows[key]
        number = row["scale"].get_value()
        row["value"].set_label(f"{number:.{row['decimals']}f}{row['unit']}")

    def _place(self, key: str, number: Optional[float]) -> None:
        if number is not None:
            self._rows[key]["scale"].set_value(number)
            self._show_value(key)

    def show_states(self, states: List[HdrState], selected: str, mine: Mapping) -> None:
        """
        Args:
            states: The monitors, in the order of jff.
            selected: The one the controls belong to.
            mine: Its own mode, empty when there is none yet.
        """
        self._updating = True
        try:
            names = [state.name for state in states]
            if list(self._cards) != names:
                self._rebuild_cards(names)
            current = next(state for state in states if state.name == selected)
            self._monitor = selected
            for state in states:
                self._show_card(state, state.name == selected and len(states) > 1)
            self._show_controls(current, bool(mine))
        finally:
            self._updating = False

    def _rebuild_cards(self, names: List[str]) -> None:
        for card in self._cards.values():
            self.monitors.remove(card["card"])
        self._cards = {name: self._build_card(name) for name in names}
        for index, card in enumerate(self._cards.values()):
            alone = index % 2 == 0 and index == len(names) - 1
            self.monitors.attach(
                card["card"], index % 2, index // 2, 2 if alone else 1, 1
            )

    def _show_card(self, state: HdrState, selected: bool) -> None:
        card = self._cards[state.name]
        card["state"].set_label(status_text(state))
        card["switch"].set_active(state.requested)
        card["switch"].set_tooltip_text(
            tr("Turn HDR off") if state.requested else tr("Turn HDR on")
        )
        _mark(card["card"], "calendar-today", state.active)
        _mark(card["card"], "selected", selected)

    def _show_controls(self, state: HdrState, has_mine: bool) -> None:
        self.controls.set_visible(state.requested)
        self.reset.set_visible(bool(state.changed))
        if not state.requested:
            self.set_visible_child_name("main")
            self.show_message(
                tr(
                    "HDR is off on {name}. Turn it on to choose a look.",
                    name=state.name,
                )
            )
            return
        failed = not state.active
        self.show_message(
            tr(
                "The monitor is not showing HDR: {reason}",
                reason=state.reason or tr("jff gives no reason"),
            )
            if failed
            else "",
            bad=failed,
        )
        look = look_of(state)
        current = mode_of(look)
        for key, button in self._modes.items():
            _mark(button, "on", key == current)
        note = next((mode.note for mode in MODES if mode.key == current), "")
        if current == MINE:
            note = tr("Your own settings")
        self.mode_note.set_label(note)
        self._modes[MINE].set_tooltip_text(
            tr("Your own settings")
            if has_mine or current == MINE
            else tr("Make your own")
        )

        for key in ("sdr_white", "contrast", "black_level", "saturation"):
            self._place(key, look[key])
        for key, gain in zip(GAINS, state.white_balance):
            self._place(key, gain)
        # Without a peak nothing is known to show, so nothing can be sent by mistake.
        self.peak_row.set_visible(state.peak is not None)
        self._place("peak", state.peak)
        self.own_peak.set_visible(state.peak_set is not None)
        for key, buttons in self._choices.items():
            for value, button in buttons.items():
                _mark(button, "on", value == look[key])
        self.tuning_title.set_label(tr("Fine tuning · {name}", name=state.name))

    def show_message(self, text: str, bad: bool = False) -> None:
        """A line under the monitors, "" for none."""
        self.message.set_label(text)
        self.message.set_visible(bool(text))
        _mark(self.message, "bad", bad)

    def show_note(self, text: str) -> None:
        """A line on the fine tuning page."""
        self.tuning_note.set_label(text)
        self.tuning_note.set_visible(bool(text))

    def show_unavailable(self, text: str) -> None:
        """jff could not be asked."""
        self.controls.set_visible(False)
        self.reset.set_visible(False)
        self.set_visible_child_name("main")
        self.show_message(text, bad=True)

    def open_tuning(self) -> None:
        self.set_visible_child_name("tuning")

    def close_tuning(self) -> None:
        self.show_note("")
        self.set_visible_child_name("main")
