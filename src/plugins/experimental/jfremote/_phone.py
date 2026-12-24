"""Everything about one phone, on one page."""

from gi.repository import Gtk

from src.shared.i18n import tr
from src.shared.monitor_layout import monitor_rects

from . import _model as model
from ._widgets import Chips, Page, badge, button, card, chip, entry_row, icon
from ._widgets import label, row, switch

DESK_WIDTH, DESK_HEIGHT = 560, 150


def desk(outputs, places):
    """What ``monitor_rects`` draws: the outputs where the compositor has them,
    or side by side when it doesn't say."""
    names = {o.name for o in outputs}
    found = [p for p in places if p.get("name") in names and p.get("geometry")]
    if len(found) == len(names):
        return found
    x, line = 0, []
    for output in outputs:
        width, height = output.width or 1920, output.height or 1080
        line.append(
            {
                "name": output.name,
                "geometry": {"x": x, "y": 0, "width": width, "height": height},
            }
        )
        x += width
    return line


class PhonePage(Page):
    def __init__(self, actions):
        super().__init__(actions)
        self.phone_id = None
        self.renaming = False
        self.removing = False
        self.about = None
        self.screen_buttons = {}

    def show_phone(self, phone_id):
        if phone_id != self.phone_id:
            self.phone_id = phone_id
            self.renaming = self.removing = False
            self.forget()

    def back_out(self):
        """Leaves the name field or the question; False when there was none."""
        if not self.renaming and not self.removing:
            return False
        self._ask(renaming=False, removing=False)
        return True

    def _ask(self, renaming, removing):
        self.renaming, self.removing = renaming, removing
        root = self.get_root()
        if root is not None:
            root.set_focus(None)
        self.forget()
        self.actions.redraw()

    def _phone(self, state):
        return next((d for d in state.devices if d.device_id == self.phone_id), None)

    def _streams(self, state):
        return [
            s
            for s in state.sessions
            if s.device_id == self.phone_id and s.kind != "control"
        ]

    def signature(self, state):
        phone, client = self._phone(state), state.client(self.phone_id)
        return (
            self.renaming,
            self.removing,
            phone
            and (phone.name, phone.permissions, tuple(phone.allowed_outputs), phone.menu),
            client and (client.model, client.mac),
            state.is_live(self.phone_id),
            tuple((o.name, o.width, o.height, o.transient) for o in state.outputs),
            repr(state.places),
            tuple((s.session_id, s.detail) for s in self._streams(state)),
        )

    def build(self, state):
        phone = self._phone(state)
        self.about = None
        self.screen_buttons = {}
        if phone is None:
            return
        self.body.append(self._header(state, phone))
        self.body.append(self._screens(state, phone))
        self._permissions(phone)
        streams = self._streams(state)
        if streams:
            self.body.append(self._live(streams))
        self.body.append(self._footer(phone))

    def tick(self, state):
        phone = self._phone(state)
        if phone is None or self.about is None:
            return
        client = state.client(phone.device_id)
        if not state.is_live(phone.device_id):
            parts = [model.seen_text(phone.last_seen, state.now), phone.last_ip]
        else:
            started = state.connected_since(phone.device_id)
            parts = [
                tr(
                    "Connected for {duration}",
                    duration=model.duration(state.now - started),
                )
                if started
                else tr("Connected")
            ]
            if client:
                parts += [
                    model.mode_label(client.mode),
                    model.transport_label(client.transport),
                    client.client_ip or phone.last_ip,
                ]
            else:
                parts.append(phone.last_ip)
        self.about.set_text(" · ".join(p for p in parts if p and p != "-"))

    # Parts of the page

    def _header(self, state, phone):
        box = Gtk.Box(spacing=14)
        live = state.is_live(phone.device_id)
        picture = badge("device-mobile", 26, big=True)
        if live:
            picture.add_css_class("on")
        box.append(picture)
        words = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        if self.renaming:
            entry = Gtk.Entry(text=phone.name, hexpand=True, max_length=60)

            def save(*_):
                name = entry.get_text().strip()
                self._ask(renaming=False, removing=False)
                if name and name != phone.name:
                    self.actions.rename(phone.device_id, name)

            entry.connect("activate", save)
            entry.connect("map", lambda e: e.grab_focus())
            line = Gtk.Box(spacing=8)
            line.append(entry)
            line.append(button(tr("Save"), save, "jfremote-go"))
            words.append(line)
        else:
            line = Gtk.Box(spacing=6)
            line.append(label(phone.name, "jfremote-title"))
            line.append(
                button(
                    "",
                    lambda: self._ask(renaming=True, removing=False),
                    icon_name="pencil",
                    tooltip=tr("Rename this phone"),
                )
            )
            words.append(line)
        self.about = label("", "jfremote-dim")
        client = state.client(phone.device_id)
        details = [tr("Paired as {device_id}", device_id=phone.device_id)]
        if client and client.model and client.model != phone.name:
            details.insert(0, client.model)
        if client and client.mac:
            details.append(client.mac)
        self.about.set_tooltip_text("\n".join(details))
        words.append(self.about)
        box.append(words)
        if live:
            box.append(
                button(
                    tr("Disconnect"),
                    lambda: self.actions.disconnect_phone(phone.device_id),
                    "jfremote-plain",
                )
            )
        return box

    def _screens(self, state, phone):
        rules = phone.allowed_outputs
        real = [o for o in state.outputs if not o.transient]
        virtual = [o.name for o in state.outputs if o.transient]
        shown = [o.name for o in state.outputs]

        box = card(tr("Screens it may see"))
        box.append(
            label(
                tr("Click a screen to show it to this phone or to hide it.")
                if any(model.sees(name, rules) for name in shown)
                else tr("It sees no screen yet. Click one to show it."),
                "jfremote-dim",
                wrap=True,
            )
        )

        def change(name, on):
            self.actions.set_screens(
                phone.device_id, model.with_screen(rules, name, on, shown)
            )

        rects = monitor_rects(desk(real, state.places), DESK_WIDTH, DESK_HEIGHT)
        if rects:
            drawing = Gtk.Fixed(halign=Gtk.Align.CENTER)
            drawing.set_size_request(DESK_WIDTH, DESK_HEIGHT)
            for name, (x, y, width, height) in rects.items():
                on = model.sees(name, rules)
                drawing.put(self._screen(name, on, width, height, change), x, y)
            box.append(drawing)
        elif not virtual:
            box.append(label(tr("jff reports no screens."), "jfremote-dim"))

        rest = model.other_rules(rules, shown)
        if virtual or rest:
            line = Chips()
            for name in virtual:
                line.add(name, self._virtual(name, model.sees(name, rules), change))
            for rule in rest:
                kept = [r for r in rules if r != rule]
                line.add(
                    rule,
                    chip(
                        rule,
                        lambda kept=kept: self.actions.set_screens(
                            phone.device_id, kept
                        ),
                        tr("Take {rule} away", rule=rule),
                    ),
                )
            box.append(line)
        more = Gtk.Expander(label=tr("Allow by name"))
        more.add_css_class("jfremote-more")
        field, _ = entry_row(
            tr("A name or pattern, for example TRANSIENT*"),
            tr("Allow"),
            lambda text: self.actions.set_screens(
                phone.device_id, [*[r for r in rules if r != text], text]
            ),
        )
        field.set_margin_top(8)
        more.set_child(field)
        box.append(more)
        return box

    def _screen(self, name, on, width, height, change):
        inside = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        inside.append(icon("eye" if on else "eye-off", 20))
        if height >= 48:
            inside.append(label(name, center=True))
        widget = Gtk.Button(child=inside)
        widget.add_css_class("jfremote-screen")
        if on:
            widget.add_css_class("on")
        widget.set_size_request(width, height)
        widget.set_overflow(Gtk.Overflow.HIDDEN)
        words = (
            tr("Hide {name} from this phone", name=name)
            if on
            else tr("Show {name} to this phone", name=name)
        )
        widget.set_tooltip_text(words)
        widget.update_property([Gtk.AccessibleProperty.LABEL], [words])
        widget.connect("clicked", lambda _: change(name, not on))
        self.screen_buttons[name] = widget
        return widget

    def _virtual(self, name, on, change):
        widget = button(
            name,
            lambda: change(name, not on),
            "jfremote-toggle",
            icon_name="eye" if on else "eye-off",
            tooltip=tr("Hide {name}", name=name)
            if on
            else tr("Show {name}", name=name),
        )
        if on:
            widget.add_css_class("on")
        return widget

    def _permissions(self, phone):
        control = phone.permissions == "control"
        may_control = card()
        may_control.append(
            row(
                tr("Control the computer"),
                tr("Off: it can only watch"),
                switch(
                    control,
                    lambda on: self.actions.set_access(phone.device_id, on),
                    tr("Control the computer"),
                ),
            )
        )
        self.body.append(may_control)

        menu = switch(
            phone.menu and control,
            lambda on: self.actions.set_menu(phone.device_id, on),
            tr("Use the menu"),
        )
        menu.set_sensitive(control)
        may_menu = card()
        may_menu.append(
            row(
                tr("Use the menu"),
                tr("Apps, Steam, commands and monitors")
                if control
                else tr("Needs control of the computer"),
                menu,
            )
        )
        self.body.append(may_menu)

    def _live(self, streams):
        box = card(tr("Open right now"))
        for stream in streams:
            words = model.STREAM_LABELS.get(stream.kind, stream.kind.capitalize())
            box.append(
                row(
                    words,
                    stream.detail or None,
                    button(
                        "",
                        lambda sid=stream.session_id: self.actions.stop_stream(sid),
                        icon_name="x",
                        tooltip=tr("Stop: {words}", words=words),
                    ),
                )
            )
        return box

    def _footer(self, phone):
        box = Gtk.Box(spacing=8)
        paired = (
            tr("Paired on {day}", day=model.day(phone.created))
            if phone.created
            else tr("Paired phone")
        )
        if self.removing:
            paired = tr("It has to be paired again to come back.")
        words = label(paired, "jfremote-dim")
        words.set_hexpand(True)
        box.append(words)
        if self.removing:
            box.append(
                button(
                    tr("Keep"),
                    lambda: self._ask(renaming=False, removing=False),
                    "jfremote-plain",
                )
            )
            box.append(
                button(
                    tr("Remove {name}", name=phone.name),
                    lambda: self.actions.remove_phone(phone.device_id),
                    "jfremote-danger",
                )
            )
        else:
            box.append(
                button(
                    tr("Remove phone"),
                    lambda: self._ask(renaming=False, removing=True),
                    "jfremote-danger",
                    icon_name="trash",
                )
            )
        return box


