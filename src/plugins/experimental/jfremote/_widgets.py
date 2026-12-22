"""Small builders shared by the pages of the window."""

from gi.repository import Gtk, Pango


def label(text="", *classes, wrap=False, center=False):
    widget = Gtk.Label(label=text, xalign=0.5 if center else 0.0)
    if wrap:
        widget.set_wrap(True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if center:
            widget.set_justify(Gtk.Justification.CENTER)
    else:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    for name in classes:
        widget.add_css_class(name)
    return widget


def icon(name, size=18):
    image = Gtk.Image.new_from_icon_name(f"tabler-{name}-symbolic")
    image.set_pixel_size(size)
    return image


def badge(name, size, big=False):
    """An icon on a round ground."""
    image = icon(name, size)
    image.add_css_class("jfremote-badge")
    if big:
        image.add_css_class("big")
    image.set_valign(Gtk.Align.CENTER)
    image.set_halign(Gtk.Align.CENTER)
    return image


def button(text, on_click, *classes, icon_name=None, tooltip=None):
    widget = Gtk.Button()
    if icon_name and text:
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        row.append(icon(icon_name, 16))
        row.append(Gtk.Label(label=text))
        widget.set_child(row)
    elif icon_name:
        widget.set_child(icon(icon_name, 16))
        widget.add_css_class("jfremote-icon-button")
    else:
        widget.set_label(text)
    for name in classes:
        widget.add_css_class(name)
    if tooltip:
        widget.set_tooltip_text(tooltip)
        widget.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
    widget.set_valign(Gtk.Align.CENTER)
    widget.connect("clicked", lambda _: on_click())
    return widget


def card(title=None, spacing=10):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    box.add_css_class("jfremote-card")
    if title:
        box.append(label(title, "jfremote-strong"))
    return box


def row(title, subtitle=None, end=None, *, wrap=False):
    """Words on the left, a control on the right."""
    box = Gtk.Box(spacing=12)
    words = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=1,
        hexpand=True,
        valign=Gtk.Align.CENTER,
    )
    words.append(label(title, wrap=wrap))
    if subtitle:
        words.append(label(subtitle, "jfremote-dim", wrap=True))
    box.append(words)
    if end is not None:
        end.set_valign(Gtk.Align.CENTER)
        box.append(end)
    return box


def switch(active, on_change, tooltip):
    """``on_change(bool)`` is called for the user's clicks only."""
    widget = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
    widget.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
    widget.connect("notify::active", lambda w, _: on_change(w.get_active()))
    return widget


class Chips(Gtk.Box):
    """Chips in lines; a line takes about ``letters`` of text."""

    def __init__(self, letters=64):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.letters = letters
        self._line = None
        self._room = 0

    def add(self, text, widget):
        # The icon and the ground take the room of a few letters.
        need = len(text) + 7
        if self._line is None or need > self._room:
            self._line = Gtk.Box(spacing=6)
            self._room = self.letters
            self.append(self._line)
        self._room -= need
        self._line.append(widget)


def chip(text, on_remove, tooltip):
    box = Gtk.Box(spacing=4)
    box.add_css_class("jfremote-chip")
    box.append(Gtk.Label(label=text))
    box.append(button("", on_remove, icon_name="x", tooltip=tooltip))
    return box


def entry_row(placeholder, action, on_submit):
    """A text field and its button. ``on_submit(text)`` gets what isn't empty."""
    box = Gtk.Box(spacing=8)
    entry = Gtk.Entry(placeholder_text=placeholder, hexpand=True)

    def submit(*_):
        text = entry.get_text().strip()
        if text:
            entry.set_text("")
            on_submit(text)

    entry.connect("activate", submit)
    box.append(entry)
    box.append(button(action, submit, "jfremote-plain"))
    return box, entry


def clear(box):
    while child := box.get_first_child():
        box.remove(child)


def scrolled(child):
    view = Gtk.ScrolledWindow(
        hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, hexpand=True
    )
    view.set_child(child)
    return view


class Page(Gtk.Box):
    """A page that is drawn again only when what it shows has changed.

    ``signature`` stands for all that ``build`` draws. A page the user is
    typing in is left alone.
    """

    def __init__(self, actions):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.actions = actions
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.body.add_css_class("jfremote-page")
        self.append(scrolled(self.body))
        self._drawn = None

    def signature(self, state):
        raise NotImplementedError

    def build(self, state):
        raise NotImplementedError

    def tick(self, state):
        """Words that change by themselves, such as how long ago."""

    def forget(self):
        self._drawn = None

    def update(self, state):
        signature = self.signature(state)
        if signature != self._drawn and not self._typing():
            self._drawn = signature
            focus = self._focus()
            if focus is not None and focus.is_ancestor(self.body):
                # Else GTK looks for another one, and scrolls to it.
                self.get_root().set_focus(None)
            clear(self.body)
            self.build(state)
        self.tick(state)

    def _focus(self):
        root = self.get_root()
        return root.get_focus() if root is not None else None

    def _typing(self):
        focus = self._focus()
        return (
            isinstance(focus, Gtk.Text)
            and focus.is_ancestor(self.body)
            and bool(focus.get_text())
        )
