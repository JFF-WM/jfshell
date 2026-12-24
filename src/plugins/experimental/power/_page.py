"""The Power page of the clock popover: widgets only, the plugin does the work.

GTK comes in through the constructor (``gtk``), so the module has no top-level
GTK imports of its own.
"""


from src.shared.i18n import tr

from ._power_model import state_text

PROFILES = (
    ("power-saver", tr("Saver")),
    ("balanced", tr("Balanced")),
    ("performance", tr("Performance")),
)


class PowerPage:
    """Widgets of the Power page."""

    def __init__(self, gtk, on_profile, on_auto, on_brightness, max_height=460):
        self.gtk = gtk
        self.on_profile = on_profile
        self.on_auto = on_auto
        self.on_brightness = on_brightness
        self.updating = False
        self.has_battery = False
        self.has_profiles = False
        self.devices = None
        self.build(max_height)

    def _box(self, vertical=True, spacing=8, css=None):
        gtk = self.gtk
        orientation = (
            gtk.Orientation.VERTICAL if vertical else gtk.Orientation.HORIZONTAL
        )
        box = gtk.Box(orientation=orientation, spacing=spacing)
        if css:
            box.add_css_class(css)
        return box

    def _label(self, text="", css=None, expand=False, wrap=False):
        label = self.gtk.Label(label=text, xalign=0)
        if css:
            label.add_css_class(css)
        label.set_hexpand(expand)
        if wrap:
            label.set_wrap(True)
            label.set_max_width_chars(34)
        return label

    def build(self, max_height):
        """Create the widget tree."""
        gtk = self.gtk
        content = self._box(spacing=10, css="power-page")
        content.set_size_request(340, -1)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(10)

        content.append(self._label(tr("Power"), "power-title"))

        # Battery card
        card = self._box(css="power-card")
        top = self._box(vertical=False, spacing=14)
        self.icon = gtk.Image()
        self.icon.set_pixel_size(48)
        texts = self._box(spacing=2)
        self.percent = self._label("", "power-percent", expand=True)
        self.state = self._label(tr("Reading battery..."), "power-state", wrap=True)
        texts.append(self.percent)
        texts.append(self.state)
        top.append(self.icon)
        top.append(texts)
        self.level = gtk.LevelBar()
        self.level.set_min_value(0)
        self.level.set_max_value(100)
        # Drop the default low/high/full offsets, the colour comes from CSS.
        for name in ("low", "high", "full"):
            self.level.remove_offset_value(name)
        self.level.add_css_class("power-level")
        card.append(top)
        card.append(self.level)
        content.append(card)

        # Power profile
        self.profile_card = self._box(css="power-card")
        self.profile_card.append(self._label(tr("Power profile"), "power-card-title"))
        row = self._box(vertical=False, spacing=0)
        row.add_css_class("linked")
        row.set_homogeneous(True)
        self.profile_buttons = {}
        group = None
        for name, text in PROFILES:
            button = gtk.ToggleButton(label=text)
            button.add_css_class("power-profile")
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.connect("toggled", self._on_profile_toggled, name)
            self.profile_buttons[name] = button
            row.append(button)
        self.profile_card.append(row)
        self.auto_row = self._box(vertical=False)
        self.auto_row.append(self._label(tr("Power saver when unplugged"), expand=True))
        self.auto_switch = gtk.Switch()
        self.auto_switch.set_valign(gtk.Align.CENTER)
        self.auto_switch.connect("notify::active", self._on_auto_toggled)
        self.auto_row.append(self.auto_switch)
        self.profile_card.append(self.auto_row)
        self.profile_card.set_visible(False)
        content.append(self.profile_card)

        # Screen brightness, laptop backlight only
        self.brightness_card = self._box(css="power-card")
        self.brightness_card.append(
            self._label(tr("Screen brightness"), "power-card-title")
        )
        line = self._box(vertical=False, spacing=10)
        self.scale = gtk.Scale.new_with_range(gtk.Orientation.HORIZONTAL, 1, 100, 1)
        self.scale.set_draw_value(False)
        self.scale.set_hexpand(True)
        self.scale.connect("value-changed", self._on_scale_moved)
        self.brightness_value = self._label("", "power-value")
        self.brightness_value.set_width_chars(5)
        line.append(self.scale)
        line.append(self.brightness_value)
        self.brightness_card.append(line)
        self.brightness_card.set_visible(False)
        content.append(self.brightness_card)

        # Battery details
        self.details_card = self._box(spacing=4, css="power-card")
        self.details_card.append(self._label(tr("Battery details"), "power-card-title"))
        self.details = {}
        for key, text in (
            ("health", tr("Health")),
            ("capacity", tr("Capacity")),
            ("power", tr("Power draw")),
            ("cycles", tr("Charge cycles")),
            ("limit", tr("Charge limit")),
        ):
            line = self._box(vertical=False)
            line.append(self._label(text, expand=True))
            value = self._label("", "power-value")
            line.append(value)
            self.details[key] = (line, value)
            self.details_card.append(line)
        self.details_card.set_visible(False)
        content.append(self.details_card)

        # Peripheral batteries
        self.devices_card = self._box(spacing=4, css="power-card")
        self.devices_card.set_visible(False)
        content.append(self.devices_card)

        self.error = self._label("", "power-error", wrap=True)
        self.error.set_visible(False)
        content.append(self.error)

        self.root = gtk.ScrolledWindow()
        self.root.set_policy(gtk.PolicyType.NEVER, gtk.PolicyType.AUTOMATIC)
        self.root.set_propagate_natural_height(True)
        self.root.set_propagate_natural_width(True)
        self.root.set_max_content_height(max_height)
        self.root.set_child(content)

    # ---- updates from the plugin ----

    def update_battery(self, summary, icon_name):
        """Battery card and details; ``summary`` is None without a battery."""
        self.has_battery = summary is not None
        self.icon.set_from_icon_name(icon_name)
        self.level.set_visible(self.has_battery)
        self.details_card.set_visible(self.has_battery)
        self.auto_row.set_visible(self.has_battery)
        if summary is None:
            self.percent.set_text(tr("AC power"))
            self.state.set_text(tr("No battery found"))
            return
        self.percent.set_text(f"{summary.percent}%")
        self.state.set_text(state_text(summary))
        self.level.set_value(summary.percent)
        for css, wanted in (
            ("power-low", summary.on_battery and summary.percent <= 20),
            ("power-charging", not summary.on_battery),
        ):
            if wanted:
                self.level.add_css_class(css)
            else:
                self.level.remove_css_class(css)

        capacity = None
        if summary.energy_full is not None:
            capacity = f"{summary.energy_full:.1f} Wh"
            if summary.energy_design is not None:
                capacity += tr(
                    " of {energy_design} Wh",
                    energy_design=f"{summary.energy_design:.1f}",
                )
        power = None
        if summary.power is not None and summary.power > 0.1:
            power = f"{summary.power:.1f} W"
        values = {
            "health": None if summary.health is None else f"{summary.health}%",
            "capacity": capacity,
            "power": power,
            "cycles": None if summary.cycles is None else str(summary.cycles),
            "limit": None
            if summary.charge_limit is None
            else f"{summary.charge_limit}%",
        }
        for key, (line, label) in self.details.items():
            line.set_visible(values[key] is not None)
            label.set_text(values[key] or "")
        self.details_card.set_visible(any(v is not None for v in values.values()))

    def update_devices(self, devices):
        """One row per peripheral battery, rebuilt only when something changed."""
        if devices == self.devices:
            return
        self.devices = devices
        card = self.devices_card
        child = card.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            card.remove(child)
            child = following
        card.set_visible(bool(devices))
        if not devices:
            return
        card.append(self._label(tr("Devices"), "power-card-title"))
        for device in devices:
            line = self._box(vertical=False)
            name = self._label(device.name, expand=True)
            name.set_ellipsize(3)  # Pango.EllipsizeMode.END
            name.set_max_width_chars(26)
            value = device.level if device.percent is None else f"{device.percent}%"
            line.append(name)
            line.append(self._label(value, "power-value"))
            card.append(line)

    def update_profiles(self, current, available):
        """Mark the active profile; the card hides without power-profiles-daemon."""
        self.has_profiles = bool(available)
        self.profile_card.set_visible(self.has_profiles)
        self.updating = True
        try:
            for name, button in self.profile_buttons.items():
                button.set_visible(name in available)
                button.set_active(name == current)
        finally:
            self.updating = False

    def set_auto(self, value):
        self.updating = True
        try:
            self.auto_switch.set_active(bool(value))
        finally:
            self.updating = False

    def set_brightness(self, percent):
        self.updating = True
        try:
            self.brightness_card.set_visible(percent is not None)
            if percent is not None:
                self.scale.set_value(percent)
                self.brightness_value.set_text(f"{percent}%")
        finally:
            self.updating = False

    def set_error(self, message):
        self.error.set_text(message or "")
        self.error.set_visible(bool(message))

    # ---- widget signals ----

    def _on_profile_toggled(self, button, name):
        if not self.updating and button.get_active():
            self.on_profile(name)

    def _on_auto_toggled(self, switch, _param):
        if not self.updating:
            self.on_auto(switch.get_active())

    def _on_scale_moved(self, scale):
        if self.updating:
            return
        percent = round(scale.get_value())
        self.brightness_value.set_text(f"{percent}%")
        self.on_brightness(percent)
