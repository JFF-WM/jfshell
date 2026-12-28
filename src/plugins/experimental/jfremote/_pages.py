"""The pages that are not about one phone: pairing, desktop, privacy, off."""

import base64
import time

from gi.repository import Gdk, GLib, Gtk, Pango



from src.shared.i18n import tr

from . import _model as model
from ._widgets import Chips, Page, badge, button, card, chip, clear, entry_row, label
from ._widgets import icon, row, switch

QR_SIDE = 300
QR_PREFIX = "data:image/svg+xml;base64,"
LOG_LINES = 40


def qr_texture(data_uri):
    """A texture of the server's QR code, None when it sent none."""
    if not data_uri.startswith(QR_PREFIX):
        return None
    svg = base64.b64decode(data_uri[len(QR_PREFIX) :]).decode("utf-8")
    pixels, side = model.qr_pixels(svg, QR_SIDE)
    return Gdk.MemoryTexture.new(
        side, side, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(pixels), side * 4
    )


class PairPage(Gtk.Box):
    """A phone scans the code, a browser on another computer has it typed."""

    INTRO, WAITING, CODE, EXPIRED, FAILED = range(5)

    def __init__(self, actions, open_network):
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self.add_css_class("jfremote-page")
        self.actions = actions
        self.view_only = False
        self.browser = False
        self.stage = self.INTRO
        self.code = {}

        kinds = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, homogeneous=True)
        self.phone_button = button(
            tr("Phone"),
            lambda: self._choose(self.view_only, False),
            "jfremote-toggle",
            icon_name="device-mobile",
        )
        self.browser_button = button(
            tr("Browser"),
            lambda: self._choose(self.view_only, True),
            "jfremote-toggle",
            icon_name="world",
        )
        kinds.append(self.phone_button)
        kinds.append(self.browser_button)
        self.append(kinds)

        self.picture = Gtk.Box(halign=Gtk.Align.CENTER)
        self.title = label("", "jfremote-title", center=True)
        self.text = label("", "jfremote-dim", wrap=True, center=True)
        self.text.set_max_width_chars(48)
        self.append(self.picture)
        self.append(self.title)
        self.append(self.text)

        self.choices = Gtk.Box(
            spacing=8, halign=Gtk.Align.CENTER, homogeneous=True
        )
        self.control_button = button(
            tr("May control"),
            lambda: self._choose(False, False),
            "jfremote-toggle",
            icon_name="mouse",
        )
        self.view_button = button(
            tr("Only watch"),
            lambda: self._choose(True, False),
            "jfremote-toggle",
            icon_name="eye",
        )
        self.choices.append(self.control_button)
        self.choices.append(self.view_button)
        self.append(self.choices)

        self.buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.new_button = button(
            tr("Show the code"), self.start, "jfremote-go", icon_name="scan"
        )
        self.copy_button = button(
            tr("Copy link"),
            lambda: actions.copy(self._link(), tr("Link copied")),
            "jfremote-plain",
            icon_name="copy",
        )
        self.buttons.append(self.new_button)
        self.buttons.append(self.copy_button)
        self.append(self.buttons)

        self.warning = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, visible=False)
        self.warning.add_css_class("jfremote-card")
        self.warning_text = label("", wrap=True)
        self.warning_text.set_max_width_chars(40)
        picture = icon("alert-triangle", 18)
        picture.add_css_class("jfremote-alert")
        self.warning.append(picture)
        self.warning.append(self.warning_text)
        self.warning.append(button(tr("Look"), open_network, "jfremote-plain"))
        self.append(self.warning)
        self.show_stage(self.INTRO)

    def warn(self, words):
        """Why a phone may not get through, "" when nothing stands in its way."""
        self.warning.set_visible(bool(words))
        self.warning_text.set_text(words)

    @property
    def choice(self):
        """What the code is for: (only watch, a browser)."""
        return self.view_only and not self.browser, self.browser

    def _address(self):
        return f"https://{self.code.get('host')}:{self.code.get('port')}"

    def _link(self):
        return self._address() if self.browser else str(self.code.get("uri") or "")

    def _choose(self, view_only, browser):
        if (view_only, browser) == (self.view_only, self.browser):
            return
        self.view_only, self.browser = view_only, browser
        if self.stage in (self.CODE, self.WAITING):
            self.start()
        else:
            self.show_stage(self.stage)

    def start(self):
        self.show_stage(self.WAITING)
        self.actions.start_pairing(*self.choice)

    def show_code(self, reply):
        self.code = reply
        self.show_stage(self.CODE)

    def fail(self, error):
        self.show_stage(self.FAILED, error)

    def tick(self):
        """Once a second while a code is shown."""
        if self.stage == self.CODE:
            left = float(self.code.get("expires") or 0) - time.time()
            address = f"{self.code.get('host')}:{self.code.get('port')}"
            self.text.set_text(
                tr(
                    "Good for {countdown}. The browser warns about the certificate the first time, that is expected.",
                    countdown=model.countdown(left),
                )
                if self.browser
                else tr(
                    "Good for {countdown}. Open the jfconnect app and scan it.\nThis computer is {address}",
                    countdown=model.countdown(left),
                    address=address,
                )
            )

    def show_stage(self, stage, error=""):
        self.stage = stage
        for widget, on in (
            (self.control_button, not self.view_only),
            (self.view_button, self.view_only),
            (self.phone_button, not self.browser),
            (self.browser_button, self.browser),
        ):
            (widget.add_css_class if on else widget.remove_css_class)("on")
        # a browser that may only watch has nothing to do
        self.choices.set_visible(not self.browser)
        clear(self.picture)
        texture = qr_texture(str(self.code.get("qr") or "")) if (
            stage == self.CODE and not self.browser
        ) else None
        if stage == self.CODE and self.browser:
            typed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            typed.add_css_class("jfremote-card")
            for words, name in (
                (self._address(), "jfremote-address"),
                (str(self.code.get("code") or ""), "jfremote-typed"),
            ):
                line = label(words, name, center=True)
                line.set_ellipsize(Pango.EllipsizeMode.NONE)
                line.set_selectable(True)
                line.set_focusable(False)
                typed.append(line)
            self.picture.append(typed)
        elif texture is not None:
            code = Gtk.Picture(paintable=texture, can_shrink=False)
            code.add_css_class("jfremote-code")
            code.set_overflow(Gtk.Overflow.HIDDEN)
            code.set_alternative_text(tr("Pairing code"))
            self.picture.append(code)
        elif stage == self.WAITING:
            wait = Gtk.Spinner(spinning=True)
            wait.set_size_request(QR_SIDE, QR_SIDE)
            wait.add_css_class("jfremote-wait")
            self.picture.append(wait)
        else:
            self.picture.append(
                badge("world" if self.browser else "scan", 34, big=True)
            )
        self.title.set_text(
            {
                self.INTRO: tr("Pair a browser") if self.browser else tr("Pair a phone"),
                self.WAITING: tr("Making a code"),
                self.CODE: tr("Open the address there and type the code")
                if self.browser
                else tr("Scan with the phone"),
                self.EXPIRED: tr("The code ran out"),
                self.FAILED: tr("No code this time"),
            }[stage]
        )
        self.text.set_text(
            {
                self.INTRO: tr(
                    "Use the apps and games of this computer in a browser on another one. "
                    "That browser may open anything here."
                )
                if self.browser
                else tr(
                    "Use your phone as a touchpad, a gamepad or a screen. "
                    "Choose what it may do, then scan the code with the jfconnect app."
                ),
                self.WAITING: "",
                self.EXPIRED: tr("Codes are good for a short time only."),
                self.FAILED: error,
            }.get(stage, "")
        )
        if stage == self.CODE and texture is None and not self.browser:
            self.title.set_text(tr("Open this link on the phone"))
        self.new_button.set_visible(stage in (self.INTRO, self.EXPIRED, self.FAILED))
        self.copy_button.set_visible(stage == self.CODE)
        self.tick()


class DesktopPage(Page):
    """Scripts, the screens' power, the phone's pointer."""

    def __init__(self, actions):
        super().__init__(actions)
        self._cursor_source = None

    @staticmethod
    def _changed(state):
        """What phones have changed on the desktop, in words."""
        now = state.status.get("overrides") or {}
        words = []
        if now.get("scales_active"):
            words.append(tr("screens are zoomed"))
        if now.get("layers_hidden"):
            words.append(tr("panels are hidden"))
        if now.get("dragging"):
            words.append(tr("a window is being dragged"))
        return words

    def signature(self, state):
        return (
            tuple(state.scripts),
            tuple((m.name, m.width, m.height, m.enabled) for m in state.monitors),
            tuple(self._changed(state)),
            state.status.get("cursor_size"),
        )

    def build(self, state):
        self.body.append(label(tr("Scripts and screens"), "jfremote-title"))
        scripts = card(tr("Scripts"))
        for name, words in state.scripts:
            scripts.append(
                row(
                    words,
                    None,
                    button(
                        tr("Run"),
                        lambda n=name, w=words: self.actions.run_script(n, w),
                        "jfremote-plain",
                        icon_name="player-play",
                        tooltip=tr("Run {name}", name=name),
                    ),
                )
            )
        if not state.scripts:
            scripts.append(
                label(
                    tr(
                        "Put Python scripts in jfremote's scripts folder to run them here "
                        "and from the phone."
                    ),
                    "jfremote-dim",
                    wrap=True,
                )
            )
        self.body.append(scripts)

        screens = card(tr("Screens"))
        lit = sum(m.enabled for m in state.monitors)
        for monitor in state.monitors:
            power = switch(
                monitor.enabled,
                lambda on, n=monitor.name: self.actions.set_monitor(n, on),
                tr("{name} is on", name=monitor.name),
            )
            if monitor.enabled and lit < 2:
                power.set_sensitive(False)
                power.set_tooltip_text(tr("The only screen that is on"))
            size = (
                f"{monitor.width} × {monitor.height}"
                if monitor.width and monitor.height
                else (tr("On") if monitor.enabled else tr("Off"))
            )
            screens.append(row(monitor.name, size, power))
        if not state.monitors:
            screens.append(label(tr("jff reports no screens."), "jfremote-dim"))
        self.body.append(screens)

        pointer = card()
        size = state.status.get("cursor_size")
        spin = Gtk.SpinButton.new_with_range(1, 512, 4)
        spin.set_numeric(True)
        spin.set_value(size if isinstance(size, (int, float)) else 64)
        spin.connect("value-changed", self._cursor_changed)
        pointer.append(
            row(tr("Pointer size"), tr("While a phone moves it, in pixels"), spin)
        )
        self.body.append(pointer)

        changed = self._changed(state)
        back = card()
        back.append(
            row(
                tr("Put the desktop back"),
                tr("Now: ") + ", ".join(changed)
                if changed
                else tr(
                    "Zoom, panels, pointer and dragging, if a phone left them changed"
                ),
                button(
                    tr("Put back"),
                    self.actions.restore_desktop,
                    "jfremote-go" if changed else "jfremote-plain",
                    icon_name="restore",
                ),
            )
        )
        self.body.append(back)

    def _cursor_changed(self, spin):
        """Waits for the last click on + or - before it asks the server."""
        if self._cursor_source is not None:
            GLib.source_remove(self._cursor_source)

        def send():
            self._cursor_source = None
            self.actions.set_cursor_size(spin.get_value_as_int())
            return False

        self._cursor_source = GLib.timeout_add(600, send)


class PrivacyPage(Page):
    """What phones never see, who was turned away, what happened."""

    def signature(self, state):
        status = state.status
        return (
            tuple(status.get("private_apps") or []),
            tuple(i.get("ip") for i in status.get("locked_ips") or []),
            tuple(state.log[-3:]),
            len(state.log),
            tuple(status.get(k) for k in ("host", "port", "fingerprint")),
            repr({k: v for k, v in (status.get("bluetooth") or {}).items()}),
            time.strftime("%d"),
        )

    def build(self, state):
        status = state.status
        self.body.append(label(tr("Privacy and activity"), "jfremote-title"))

        private = card(tr("Private apps"))
        private.append(
            label(tr("Phones never see or hear these."), "jfremote-dim", wrap=True)
        )
        apps = [str(a) for a in status.get("private_apps") or []]
        if apps:
            line = Chips()
            for app in apps:
                line.add(
                    app,
                    chip(
                        app,
                        lambda a=app: self.actions.set_private(a, False),
                        tr("Take {app} off the list", app=app),
                    ),
                )
            private.append(line)
        field, _ = entry_row(
            tr("App id or pattern, for example *keepass*"),
            tr("Add"),
            lambda text: self.actions.set_private(text, True),
        )
        private.append(field)
        self.body.append(private)

        locked = status.get("locked_ips") or []
        if locked:
            blocked = card(tr("Blocked addresses"))
            for item in locked:
                address = str(item.get("ip", ""))
                left = model.duration(float(item.get("seconds_left") or 0))
                blocked.append(
                    row(
                        address,
                        tr("Too many wrong tries, blocked for {left} more", left=left),
                        button(
                            tr("Unblock"),
                            lambda a=address: self.actions.unblock(a),
                            "jfremote-plain",
                        ),
                    )
                )
            if len(locked) > 1:
                blocked.append(
                    button(
                        tr("Unblock all"),
                        lambda: self.actions.unblock(None),
                        "jfremote-plain",
                    )
                )
            self.body.append(blocked)

        self.body.append(self._activity(state))
        self.body.append(self._connection(status))

    def _activity(self, state):
        box = card()
        top = Gtk.Box()
        title = label(tr("Activity"), "jfremote-strong")
        title.set_hexpand(True)
        top.append(title)
        top.append(
            button(
                tr("Copy log"),
                lambda: self.actions.copy("\n".join(state.log), tr("Log copied")),
                "jfremote-plain",
                icon_name="copy",
            )
        )
        box.append(top)
        found = model.activity(state.log, LOG_LINES)
        grid = Gtk.Grid(column_spacing=14, row_spacing=6)
        for line, (when, what) in enumerate(found):
            clock = label(when, "jfremote-dim", "jfremote-clock")
            clock.set_valign(Gtk.Align.START)
            grid.attach(clock, 0, line, 1, 1)
            words = label(what, wrap=True)
            words.set_hexpand(True)
            grid.attach(words, 1, line, 1, 1)
        box.append(grid if found else label(tr("Nothing yet."), "jfremote-dim"))
        return box

    def _connection(self, status):
        bluetooth = status.get("bluetooth") or {}
        if not bluetooth.get("enabled"):
            state = tr("Off in jfremote's config")
        elif bluetooth.get("registered"):
            state = tr(
                "Ready, {active_links} connected",
                active_links=bluetooth.get("active_links", 0),
            )
        else:
            state = tr("On, but the adapter is not ready")
        fingerprint = str(status.get("fingerprint") or "")
        inside = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=10
        )
        inside.append(
            row(tr("Address"), f"https://{status.get('host')}:{status.get('port')}")
        )
        inside.append(row("Bluetooth", state))
        if fingerprint:
            inside.append(
                row(
                    tr("Certificate fingerprint"),
                    fingerprint,
                    button(
                        "",
                        lambda: self.actions.copy(
                            fingerprint, tr("Fingerprint copied")
                        ),
                        icon_name="copy",
                        tooltip=tr("Copy the fingerprint"),
                    ),
                )
            )
        box = card()
        details = Gtk.Expander(label=tr("Connection details"))
        details.add_css_class("jfremote-more")
        details.set_child(inside)
        box.append(details)
        return box


class OffPage(Page):
    """Shown instead of everything else while jfremote is not running."""

    def __init__(self, actions):
        super().__init__(actions)
        self.body.set_valign(Gtk.Align.CENTER)
        self.body.set_halign(Gtk.Align.CENTER)
        self.body.set_size_request(440, -1)
        self.power = None

    def signature(self, state):
        return state.starting, state.found, state.error, state.start_with_panel

    def build(self, state):
        self.body.append(badge("device-mobile", 34, big=True))
        self.body.append(
            label(
                tr("Turning on") if state.starting else tr("Phone remote is off"),
                "jfremote-title",
                center=True,
            )
        )
        self.body.append(
            label(
                tr("Use your phone as a touchpad, a gamepad or a screen"),
                "jfremote-dim",
                wrap=True,
                center=True,
            )
        )
        if state.starting:
            self.body.append(Gtk.Spinner(spinning=True, height_request=42))
            return
        if state.error:
            box = card()
            box.add_css_class("jfremote-error")
            words = label(state.error, wrap=True)
            words.set_max_width_chars(52)
            box.append(words)
            self.body.append(box)
        if not state.found:
            box = card(tr("Where is jfremote?"))
            box.append(
                label(
                    tr("The folder with jfremote.py, or the command that starts it."),
                    "jfremote-dim",
                    wrap=True,
                )
            )
            field, _ = entry_row("~/jfremote", tr("Use it"), self.actions.set_command)
            box.append(field)
            self.body.append(box)
            return
        self.power = button(
            tr("Turn on"), self.actions.turn_on, "jfremote-go", icon_name="power"
        )
        self.power.set_halign(Gtk.Align.CENTER)
        self.power.add_css_class("wide")
        self.body.append(self.power)
        start = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        start.append(Gtk.Label(label=tr("Start with the computer")))
        start.append(
            switch(
                state.start_with_panel,
                self.actions.set_start_with_panel,
                tr("Start with the computer"),
            )
        )
        self.body.append(start)
