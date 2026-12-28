"""The page about the network: who may connect, and does the firewall let them."""

from gi.repository import Gtk

from src.shared.i18n import tr

from . import _firewall as firewall
from . import _model as model
from ._widgets import Page, button, card, entry_row, icon, label, row, switch


class NetworkPage(Page):
    def signature(self, state):
        status = state.status
        return (
            repr([status.get(k) for k in ("networks", "own_networks", "port")]),
            tuple(i.get("ip") for i in status.get("refused") or []),
            tuple(self._works(state, n) for n in status.get("networks") or []),
            state.firewall,
        )

    @staticmethod
    def _works(state, network):
        """A phone of that network is here: whatever the firewall says, it is open."""
        return any(firewall.inside(s.ip, network) for s in state.sessions)

    def build(self, state):
        self.body.append(label(tr("Network"), "jfremote-title"))
        networks = state.status.get("networks")
        if networks is None:
            box = card()
            box.append(
                label(
                    tr("Update jfremote and restart it to choose the networks here."),
                    wrap=True,
                )
            )
            self.body.append(box)
            return
        problem = model.network_problem(state)
        if problem:
            box = card()
            box.add_css_class("jfremote-error")
            line = Gtk.Box(spacing=10)
            line.append(icon("alert-triangle", 18))
            line.append(label(problem, wrap=True))
            box.append(line)
            self.body.append(box)
        self.body.append(self._who(state, networks))
        refused = state.status.get("refused") or []
        if refused:
            self.body.append(self._refused(state, networks, refused))
        self.body.append(self._firewall(state, networks))

    def _who(self, state, networks):
        box = card(tr("Who may connect"))
        box.append(
            label(
                tr("Phones from any other network are turned away, paired or not."),
                "jfremote-dim",
                wrap=True,
            )
        )
        shown = set()
        for item in state.status.get("own_networks") or []:
            own = str(item.get("network"))
            covering = [n for n in networks if firewall.covers(n, own)]
            if own in shown:
                continue
            shown.update([own, *covering])
            box.append(
                row(
                    own,
                    tr("This computer's network, {name}", name=item.get("name")),
                    switch(
                        bool(covering),
                        lambda on, n=own, c=tuple(covering): self.actions.set_networks(
                            [*networks, n]
                            if on
                            else [other for other in networks if other not in c]
                        ),
                        tr("{network} may connect", network=own),
                    ),
                )
            )
        for network in networks:
            if network in shown:
                continue
            box.append(
                row(
                    network.removesuffix("/32"),
                    tr("One device")
                    if network.endswith("/32")
                    else tr("Another network"),
                    button(
                        "",
                        lambda n=network: self.actions.set_networks(
                            [other for other in networks if other != n]
                        ),
                        icon_name="x",
                        tooltip=tr("Do not allow {network}", network=network),
                    ),
                )
            )
        field, _ = entry_row(
            tr("Network or address, for example 192.168.1.0/24"),
            tr("Allow"),
            lambda text: self.actions.add_network(text),
        )
        box.append(field)
        return box

    def _refused(self, state, networks, refused):
        box = card(tr("Turned away"))
        own = [str(i.get("network")) for i in state.status.get("own_networks") or []]
        for item in refused[:5]:
            address = str(item.get("ip", ""))
            ago = model.duration(max(0.0, state.now - float(item.get("at") or 0)))
            home = next((n for n in own if firewall.inside(address, n)), address)
            box.append(
                row(
                    address,
                    tr("{duration} ago, its network may not connect", duration=ago),
                    button(
                        tr("Allow"),
                        lambda n=home: self.actions.add_network(n),
                        "jfremote-plain",
                        tooltip=tr("Allow {network}", network=home),
                    ),
                )
            )
        return box

    def _firewall(self, state, networks):
        port = int(state.status.get("port") or 5000)
        found = state.firewall or firewall.Firewall()
        box = card(tr("Firewall"))
        if not found.name:
            box.append(
                label(
                    tr("No firewall is on, port {port} needs nothing.", port=port),
                    "jfremote-dim",
                    wrap=True,
                )
            )
            return box
        if found.name != "ufw":
            about = tr(
                "{name} is on, and its rules cannot be read here. Phones need port {port}, TCP and UDP.",
                name=found.name,
                port=port,
            )
        elif found.rules is None:
            about = tr(
                "ufw is on. Phones need port {port}. Your password is needed to see the rules.",
                port=port,
            )
        else:
            about = tr("ufw is on. Phones need port {port}.", port=port)
        box.append(label(about, "jfremote-dim", wrap=True))

        closed = []
        for network in networks:
            is_open = self._works(state, network) or found.is_open(network, port)
            if not is_open:
                closed.append(network)
            words = {
                True: tr("Port open"),
                False: tr("Blocked"),
                None: tr("Not checked"),
            }[is_open]
            mark = label(words, "jfremote-state")
            if is_open is not None:
                mark.add_css_class("open" if is_open else "blocked")
            box.append(row(network.removesuffix("/32"), None, mark))

        if found.name == "ufw":
            for network in found.left_open(networks, port):
                box.append(
                    row(
                        network.removesuffix("/32"),
                        tr("Still open, but it may not connect any more"),
                        button(
                            tr("Close"),
                            lambda n=network: self.actions.change_firewall(
                                [("delete", n)]
                            ),
                            "jfremote-plain",
                        ),
                    )
                )
        buttons = Gtk.Box(spacing=8)
        if found.name == "ufw" and closed:
            buttons.append(
                button(
                    tr("Open port {port}", port=port),
                    lambda: self.actions.change_firewall(
                        [("allow", n) for n in closed]
                    ),
                    "jfremote-go",
                )
            )
        if found.name == "ufw" and found.rules is None:
            buttons.append(
                button(
                    tr("Check"),
                    lambda: self.actions.change_firewall([]),
                    "jfremote-plain",
                )
            )
        lines = [firewall.command(found.name, n, port) for n in closed]
        if any(lines):
            buttons.append(
                button(
                    tr("Copy command"),
                    lambda: self.actions.copy("\n".join(lines), tr("Command copied")),
                    "jfremote-plain",
                    icon_name="copy",
                )
            )
        if buttons.get_first_child():
            box.append(buttons)
        return box
