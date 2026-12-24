"""The Bluetooth page: the path of the sound, then the devices."""

from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from gi.repository import Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from ._bluetooth_audio import CALLS, MUSIC, Audio, Report
from ._bluetooth_model import BtDevice, battery_icon

LIST_HEIGHT = 300
_MODES = (
    (MUSIC, tr("Music"), tr("Best sound, the microphone is off")),
    (CALLS, tr("Calls"), tr("The microphone is on, the sound quality is lower")),
)
_HINT = tr(
    "Put your device in pairing mode. On headphones, usually hold the power "
    "button until the light blinks."
)


class Row(NamedTuple):
    """What a device row shows besides the device."""

    busy: bool = False
    error: str = ""
    confirm_forget: bool = False
    question: Any = None
    can_play: bool = False


def _label(text: str = "", css: str = "", xalign: float = 0, wrap: bool = False):
    label = Gtk.Label(label=text, xalign=xalign)
    if css:
        label.add_css_class(css)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(36)
    else:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


def _box(vertical: bool = False, spacing: int = 0) -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=spacing)


def _clear(box: Gtk.Box) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


class BluetoothView(Gtk.Box):
    """
    Args:
        on_action: Called as ``on_action(name, device, value)`` for what the user
            does. ``device`` is None for the page's own buttons.
        add_cursor: Gives a widget the pointer cursor.
        device_icon: Turns a BlueZ icon name into one of the theme.
        has_settings: Whether there is a settings program to open.
    """

    def __init__(
        self,
        on_action: Callable[..., None],
        add_cursor: Callable[[Gtk.Widget], None],
        device_icon: Callable[[str], str],
        has_settings: bool,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("bt-page")
        self._on_action = on_action
        self._add_cursor = add_cursor
        self._device_icon = device_icon
        self._syncing_switch = False
        self.append(self._build_header(has_settings))
        self.path_box = _box(vertical=True)
        self.path_box.set_visible(False)
        self.append(self.path_box)

        self.list_box = _box(vertical=True, spacing=4)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(LIST_HEIGHT)
        scroller.set_vexpand(True)
        scroller.set_child(self.list_box)
        message = _box(vertical=True, spacing=8)
        message.set_valign(Gtk.Align.CENTER)
        message.add_css_class("bt-message")
        self.message_icon = Gtk.Image(pixel_size=40)
        self.message_label = _label(xalign=0.5, wrap=True)
        message.append(self.message_icon)
        message.append(self.message_label)
        self.content = Gtk.Stack()
        self.content.set_vhomogeneous(False)
        self.content.add_named(scroller, "list")
        self.content.add_named(message, "message")
        self.append(self.content)

    # ---- Pieces ----------------------------------------------------------

    def _button(
        self, child, css: str, action: str, device=None, value=None, tooltip: str = ""
    ) -> Gtk.Button:
        button = Gtk.Button()
        if isinstance(child, str):
            button.set_label(child)
        else:
            button.set_child(child)
        button.add_css_class(css)
        button.set_valign(Gtk.Align.CENTER)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: self._on_action(action, device, value))
        self._add_cursor(button)
        return button

    def _build_header(self, has_settings: bool) -> Gtk.Box:
        header = _box(spacing=6)
        title = _label("Bluetooth", "bt-title")
        title.set_hexpand(True)
        header.append(title)
        if has_settings:
            icon = Gtk.Image.new_from_icon_name("emblem-system-symbolic")
            header.append(
                self._button(
                    icon, "bt-icon-button", "settings", tooltip=tr("Bluetooth settings")
                )
            )
        self.add_spinner = Gtk.Spinner()
        self.add_stack = Gtk.Stack()
        self.add_stack.add_named(
            Gtk.Image.new_from_icon_name("list-add-symbolic"), "icon"
        )
        self.add_stack.add_named(self.add_spinner, "spinner")
        self.add_button = self._button(self.add_stack, "bt-icon-button", "scan")
        header.append(self.add_button)
        self.power_switch = Gtk.Switch(valign=Gtk.Align.CENTER, sensitive=False)
        self.power_switch.connect("state-set", self._on_power_switch)
        header.append(self.power_switch)
        return header

    def _on_power_switch(self, _switch, state: bool) -> bool:
        if not self._syncing_switch:
            self._on_action("power", None, state)
        return False

    # ---- State -----------------------------------------------------------

    def show_header(self, present: bool, powered: bool, scanning: bool) -> None:
        self._syncing_switch = True
        self.power_switch.set_active(powered)
        self._syncing_switch = False
        self.power_switch.set_sensitive(present)
        self.add_button.set_visible(powered)
        self.add_stack.set_visible_child_name("spinner" if scanning else "icon")
        self.add_spinner.set_spinning(scanning)
        self.add_button.set_tooltip_text(
            tr("Stop searching") if scanning else tr("Add a device")
        )

    def show_message(self, icon: str, text: str) -> None:
        self.path_box.set_visible(False)
        self.message_icon.set_from_icon_name(icon)
        self.message_label.set_label(text)
        self.content.set_visible_child_name("message")

    def show_path(
        self,
        device: Optional[BtDevice],
        report: Optional[Report],
        audio: Audio,
        busy: bool,
    ) -> None:
        """The card with the steps of the sound, hidden without a sound device."""
        _clear(self.path_box)
        self.path_box.set_visible(report is not None)
        if report is None:
            return
        card = _box(vertical=True, spacing=14)
        for css in ("calendar-card", "calendar-today", "bt-path"):
            card.add_css_class(css)
        if any(stop.state == "bad" for stop in report.stops):
            card.add_css_class("fault")

        texts = _box(vertical=True)
        texts.set_hexpand(True)
        texts.append(_label(report.title, "bt-path-title"))
        texts.append(_label(report.note, "bt-note", wrap=True))
        top = _box(spacing=10)
        top.append(texts)
        if len(audio.modes) > 1:
            modes = _box()
            modes.add_css_class("bt-modes")
            modes.set_valign(Gtk.Align.START)
            for mode, label, tooltip in _MODES:
                button = self._button(label, "bt-mode", "mode", device, mode, tooltip)
                if mode == audio.mode:
                    button.add_css_class("on")
                button.set_sensitive(not busy)
                modes.append(button)
            top.append(modes)
        card.append(top)

        grid = Gtk.Grid(row_spacing=2)
        for index, stop in enumerate(report.stops):
            if index:
                link = Gtk.Box(hexpand=True, valign=Gtk.Align.CENTER)
                link.add_css_class("bt-link")
                link.add_css_class(stop.state)
                grid.attach(link, index * 2 - 1, 0, 1, 1)
            for row, widget in enumerate(
                (
                    Gtk.Image(icon_name=stop.icon, pixel_size=28),
                    _label(stop.name, "bt-stop-name", 0.5),
                    _label(stop.value, "bt-stop-value", 0.5),
                )
            ):
                widget.add_css_class("bt-stop")
                widget.add_css_class(stop.state)
                grid.attach(widget, index * 2, row, 1, 1)
        card.append(grid)
        if report.fix:
            fix = self._button(report.fix_label, "bt-fix", report.fix, device)
            fix.set_sensitive(not busy)
            card.append(fix)
        self.path_box.append(card)

    def show_devices(
        self,
        groups: List[Tuple[str, List[BtDevice]]],
        rows: Callable[[BtDevice], Row],
        locked: bool,
        adding: bool,
    ) -> None:
        """
        Args:
            groups: Titles with their devices, the empty ones are left out.
            rows: Gives the extra state of a device row.
            locked: Something is running, so nothing else can start.
            adding: The user is looking for a new device.
        """
        _clear(self.list_box)
        for title, devices in groups:
            hint = adding and title == tr("Nearby")
            if not (devices or hint):
                continue
            self.list_box.append(_label(title, "bt-section-title"))
            if hint:
                self.list_box.append(_label(_HINT, "bt-hint", wrap=True))
            for device in devices:
                self.list_box.append(self._device_row(device, rows(device), locked))
        self.content.set_visible_child_name("list")

    def _device_row(self, device: BtDevice, row: Row, locked: bool) -> Gtk.Box:
        card = _box(vertical=True, spacing=8)
        card.add_css_class("calendar-card")
        card.add_css_class("bt-row")
        line = _box(spacing=10)
        line.append(Gtk.Image.new_from_icon_name(self._device_icon(device.icon)))
        name = _label(device.name, "bt-name")
        name.set_hexpand(True)
        line.append(name)
        if device.battery is not None:
            line.append(Gtk.Image.new_from_icon_name(battery_icon(device.battery)))
            line.append(_label(f"{device.battery}%", "bt-note"))
        card.append(line)

        if row.busy and row.question is None:
            line.append(Gtk.Spinner(spinning=True))
        elif row.question is not None:
            card.append(self._question(device, row.question))
        elif row.confirm_forget:
            card.append(
                _label(
                    tr("Forget this device? You would have to pair it again."),
                    "",
                    wrap=True,
                )
            )
            card.append(
                self._choices(
                    (tr("Cancel"), "bt-pill", "forget-cancel", None),
                    (tr("Forget"), "danger", "forget-yes", None),
                    device=device,
                )
            )
        else:
            buttons = []
            if row.can_play:
                buttons.append(self._button(tr("Play here"), "bt-pill", "use", device))
            if device.connected:
                buttons.append(
                    self._button(tr("Disconnect"), "bt-pill", "disconnect", device)
                )
            elif device.paired:
                trash = Gtk.Image.new_from_icon_name("user-trash-symbolic")
                buttons.append(
                    self._button(
                        trash,
                        "bt-icon-button",
                        "forget",
                        device,
                        tooltip=tr("Forget device"),
                    )
                )
                buttons.append(
                    self._button(tr("Connect"), "bt-pill", "connect", device)
                )
            else:
                buttons.append(self._button(tr("Pair"), "bt-pill", "pair", device))
            for button in buttons:
                button.set_sensitive(not locked)
                line.append(button)
        if row.error:
            card.append(_label(row.error, "bt-row-error", wrap=True))
        return card

    def _choices(self, *choices, device: BtDevice) -> Gtk.Box:
        line = _box(spacing=8)
        line.set_halign(Gtk.Align.END)
        for label, css, action, value in choices:
            button = self._button(label, "bt-pill", action, device, value)
            button.add_css_class(css)
            line.append(button)
        return line

    def _question(self, device: BtDevice, question) -> Gtk.Box:
        """The code of a device that is being paired."""
        box = _box(vertical=True, spacing=8)
        if question.kind == "show":
            box.append(
                _label(tr("Type this code on the device, then press Enter:"), wrap=True)
            )
        elif question.kind == "compare":
            box.append(_label(tr("Does the device show this same code?"), wrap=True))
        else:
            box.append(_label(tr("Type the code of the device:"), wrap=True))
        if question.kind == "enter":
            entry = Gtk.Entry(max_length=16)
            entry.connect(
                "activate",
                lambda e: self._on_action("answer", device, e.get_text().strip()),
            )
            box.append(entry)
            line = self._choices(
                (tr("Cancel"), "bt-pill", "answer", None), device=device
            )
            pair = Gtk.Button(label=tr("Pair"))
            pair.add_css_class("bt-pill")
            pair.connect("clicked", lambda *_: entry.emit("activate"))
            line.append(pair)
            box.append(line)
            return box
        box.append(_label(question.code, "bt-code"))
        if question.kind == "compare":
            box.append(
                self._choices(
                    (tr("No"), "bt-pill", "answer", None),
                    (tr("Yes, pair"), "bt-pill", "answer", True),
                    device=device,
                )
            )
        return box
