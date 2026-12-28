"""The inside of the window: phones on the left, one page on the right."""

from gi.repository import GLib, Gtk



from src.shared.i18n import tr

from . import _model as model
from ._network_page import NetworkPage
from ._pages import DesktopPage, OffPage, PairPage, PrivacyPage
from ._phone import PhonePage
from ._widgets import badge, button, clear, icon, label, scrolled

MESSAGE_SECONDS = 5


class RemoteView(Gtk.Stack):
    def __init__(self, actions):
        super().__init__()
        self.actions = actions
        self.state = model.State()
        self.page = None
        self._list_drawn = None
        self._message_source = None
        self.phone_buttons = {}
        self.add_css_class("jfremote-box")
        self.set_overflow(Gtk.Overflow.HIDDEN)

        self.off = OffPage(actions)
        off = Gtk.Overlay(child=self.off)
        close = self._close_button()
        close.set_halign(Gtk.Align.END)
        close.set_valign(Gtk.Align.START)
        close.set_margin_top(16)
        close.set_margin_end(16)
        off.add_overlay(close)
        self.add_named(off, "off")

        self.phone = PhonePage(actions)
        self.pair = PairPage(actions, lambda: self.show_page("network"))
        self.desktop = DesktopPage(actions)
        self.privacy = PrivacyPage(actions)
        self.network = NetworkPage(actions)
        self.pages = Gtk.Stack(hexpand=True, vexpand=True)
        self.pages.set_hhomogeneous(True)
        for name in ("phone", "pair", "desktop", "network", "privacy"):
            self.pages.add_named(getattr(self, name), name)

        self.message = label("", "jfremote-message", wrap=True)
        self.message.set_halign(Gtk.Align.CENTER)
        self.message.set_valign(Gtk.Align.END)
        self.message.set_visible(False)
        right = Gtk.Overlay(child=self.pages)
        right.add_overlay(self.message)

        main = Gtk.Box()
        main.append(self._sidebar())
        main.append(right)
        self.add_named(main, "main")

    def _close_button(self):
        return button(
            "", self.actions.close_dialog, icon_name="x", tooltip=tr("Close (Esc)")
        )

    def _sidebar(self):
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        side.add_css_class("jfremote-side")
        side.set_size_request(250, -1)
        # Or it would share the room with the pages: a child of it expands.
        side.set_hexpand(False)

        top = Gtk.Box(spacing=9)
        self.dot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.dot.add_css_class("jfremote-dot")
        self.running = label(tr("Running"), "jfremote-strong")
        self.running.set_hexpand(True)
        self.pause = Gtk.Button()
        self.pause.add_css_class("jfremote-plain")
        self.pause.connect("clicked", lambda _: self.actions.toggle_pause())
        for widget in (self.dot, self.running, self.pause):
            top.append(widget)
        side.append(top)

        self.phones = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.append(scrolled(self.phones))

        self.disconnect_all = button(
            tr("Disconnect all"), self.actions.disconnect_all, "jfremote-plain"
        )
        self.disconnect_all.set_halign(Gtk.Align.FILL)
        side.append(self.disconnect_all)
        self.pair_button = button(
            tr("Pair a device"), self.open_pairing, "jfremote-go", icon_name="scan"
        )
        side.append(self.pair_button)

        self.links = {}
        for name, words, picture in (
            ("desktop", tr("Scripts and screens"), "player-play"),
            ("network", tr("Network"), "wifi"),
            ("privacy", tr("Privacy and activity"), "shield-lock"),
        ):
            link = Gtk.Button()
            link.add_css_class("jfremote-row")
            line = Gtk.Box(spacing=10)
            line.append(icon(picture, 18))
            line.append(label(words))
            link.set_child(line)
            link.connect("clicked", lambda _, n=name: self.show_page(n))
            self.links[name] = link
            if name == "network":
                self.alert = icon("alert-triangle", 16)
                self.alert.add_css_class("jfremote-alert")
                self.alert.set_visible(False)
                self.alert.set_halign(Gtk.Align.END)
                self.alert.set_hexpand(True)
                line.append(self.alert)
            side.append(link)

        bottom = Gtk.Box(spacing=8)
        self.power = button(
            tr("Turn off"),
            self.actions.turn_off,
            "jfremote-plain",
            icon_name="power",
            tooltip=tr("Turn the phone remote off"),
        )
        self.power.set_hexpand(True)
        self.power.set_halign(Gtk.Align.START)
        bottom.append(self.power)
        bottom.append(self._close_button())
        side.append(bottom)
        return side

    # Which page

    def show_phone(self, phone_id):
        self.phone.show_phone(phone_id)
        self.show_page("phone")

    def open_pairing(self):
        if self.page == "pair" and self.pair.stage == PairPage.CODE:
            return
        self.show_page("pair")
        self.pair.start()

    def show_page(self, name):
        if self.page == "pair" and name != "pair":
            self.actions.cancel_pairing()
            self.pair.show_stage(PairPage.INTRO)
        self.message.set_visible(False)
        self.page = name
        self.pages.set_visible_child_name(name)
        self.update(self.state)

    def back_out(self):
        return self.page == "phone" and self.phone.back_out()

    def redraw(self, forget=False):
        """Draws again; ``forget`` also undoes what a refused change left."""
        if forget:
            for page in (
                self.phone,
                self.desktop,
                self.network,
                self.privacy,
                self.off,
            ):
                page.forget()
        self.update(self.state)

    def say(self, text):
        self.message.set_text(text)
        self.message.set_visible(True)
        if self._message_source is not None:
            GLib.source_remove(self._message_source)

        def hide():
            self._message_source = None
            self.message.set_visible(False)
            return False

        self._message_source = GLib.timeout_add_seconds(MESSAGE_SECONDS, hide)

    # Drawing

    def update(self, state):
        self.state = state
        self.set_visible_child_name("main" if state.online else "off")
        if not state.online:
            self.off.update(state)
            return
        self._choose_page(state)
        self._update_sidebar(state)
        self.pair.warn(model.pairing_warning(state))
        if self.page in ("phone", "desktop", "network", "privacy"):
            getattr(self, self.page).update(state)

    def _choose_page(self, state):
        """The first page, and another one when the phone shown is gone."""
        if not state.loaded:
            return
        ids = [d.device_id for d in state.devices]
        if self.page is None or (
            self.page == "phone" and self.phone.phone_id not in ids
        ):
            live = next((i for i in ids if state.is_live(i)), None)
            if ids:
                self.phone.show_phone(live or ids[0])
            self.page = "phone" if ids else "pair"
            self.pages.set_visible_child_name(self.page)

    def _update_sidebar(self, state):
        for name, on in (("paused", state.paused), ("on", not state.paused)):
            (self.dot.add_css_class if on else self.dot.remove_css_class)(name)
        self.running.set_text(tr("Paused") if state.paused else tr("Running"))
        self.pause.set_label(tr("Resume") if state.paused else tr("Pause"))
        self.pause.set_tooltip_text(
            tr("Let phones connect again")
            if state.paused
            else tr("Disconnect every phone and let none connect")
        )
        (self.pause.add_css_class if state.paused else self.pause.remove_css_class)(
            "jfremote-go"
        )
        self.pair_button.set_sensitive(not state.paused)
        self.pair_button.set_tooltip_text(
            tr("Resume first: no phone can connect while paused")
            if state.paused
            else None
        )

        problem = model.network_problem(state)
        self.alert.set_visible(bool(problem))
        self.links["network"].set_tooltip_text(problem or None)

        live = [d for d in state.devices if state.is_live(d.device_id)]
        self.disconnect_all.set_visible(len(live) > 1)
        for name, link in self.links.items():
            (link.add_css_class if name == self.page else link.remove_css_class)("on")
        shown = self.phone.phone_id if self.page == "phone" else None
        rows = [
            (d.device_id, d.name, self._about(state, d), d in live, d.device_id == shown)
            for d in state.devices
        ]
        if rows != self._list_drawn:
            self._list_drawn = rows
            clear(self.phones)
            self.phone_buttons = {}
            for item in rows:
                self.phones.append(self._phone_row(*item))
            if not rows:
                self.phones.append(label(tr("No phone is paired yet"), "jfremote-dim"))

    @staticmethod
    def _about(state, phone):
        client = state.client(phone.device_id)
        if client:
            return (
                f"{model.mode_label(client.mode)} · "
                f"{model.transport_label(client.transport)}"
            )
        if state.is_live(phone.device_id):
            return tr("Connected")
        return model.seen_text(phone.last_seen, state.now)

    def _phone_row(self, phone_id, name, about, live, selected):
        line = Gtk.Box(spacing=11)
        picture = badge("device-mobile", 20)
        if live:
            picture.add_css_class("on")
        line.append(picture)
        words = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=1, valign=Gtk.Align.CENTER
        )
        words.append(label(name))
        words.append(label(about, "jfremote-dim"))
        line.append(words)
        widget = Gtk.Button(child=line)
        widget.add_css_class("jfremote-row")
        if selected:
            widget.add_css_class("on")
        widget.connect("clicked", lambda _: self.show_phone(phone_id))
        self.phone_buttons[phone_id] = widget
        return widget
