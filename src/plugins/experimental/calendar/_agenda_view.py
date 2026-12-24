"""The card below the month: what comes next, or what is on the chosen day."""

from gi.repository import Gtk, Pango  # pyright: ignore

from src.shared.i18n import tr



HEADER_HEIGHT = 28
ROW_HEIGHT = 30
ROWS_SHOWN = 3


class AgendaView(Gtk.Box):
    """
    Args:
        on_open: Called with the id of the note whose line was clicked.
        on_add: Called when the user wants a new reminder.
    """

    def __init__(self, on_open, on_add):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("calendar-card")
        self.add_css_class("calendar-agenda")
        self._on_open = on_open
        self._shown = None

        self.title = Gtk.Label(xalign=0, hexpand=True)
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        self.title.add_css_class("calendar-agenda-title")
        self.add_button = Gtk.Button(
            icon_name="tabler-plus-symbolic", tooltip_text=tr("Add a reminder")
        )
        self.add_button.add_css_class("calendar-agenda-add")
        self.add_button.set_cursor_from_name("pointer")
        self.add_button.connect("clicked", lambda _b: on_add())
        header = Gtk.Box()
        header.set_size_request(-1, HEADER_HEIGHT)
        header.append(self.title)
        header.append(self.add_button)
        self.append(header)

        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        # Always as tall as three lines: the popover must not jump.
        scroll = Gtk.ScrolledWindow(child=self._rows, vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(ROW_HEIGHT * ROWS_SHOWN)
        scroll.set_max_content_height(ROW_HEIGHT * ROWS_SHOWN)
        self.append(scroll)

    def show(self, title, entries, empty, can_add) -> None:
        """Lists ``entries``, or says ``empty``; the same content stays untouched."""
        self.title.set_label(title)
        self.add_button.set_visible(can_add)
        content = (tuple(entries), empty)
        if content == self._shown:
            return
        self._shown = content
        while (child := self._rows.get_first_child()) is not None:
            self._rows.remove(child)
        for entry in entries:
            self._rows.append(self._row(entry))
        if not entries:
            label = Gtk.Label(label=empty, xalign=0)
            label.set_size_request(-1, ROW_HEIGHT)
            label.add_css_class("calendar-agenda-empty")
            self._rows.append(label)

    def _row(self, entry):
        line = Gtk.Box(spacing=9)
        line.set_size_request(-1, ROW_HEIGHT)
        mark = Gtk.Box()
        mark.add_css_class("calendar-agenda-mark")
        title = Gtk.Label(label=entry.title, xalign=0, hexpand=True)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.add_css_class("calendar-agenda-name")
        when = Gtk.Label(label=entry.when)
        when.add_css_class("calendar-agenda-when")
        line.append(mark)
        line.append(title)
        if entry.repeats:
            line.append(
                Gtk.Image(icon_name="tabler-repeat-symbolic", pixel_size=13)
            )
        line.append(when)
        if not entry.note_id:
            line.add_css_class("holiday")
            line.set_tooltip_text(entry.title)
            return line
        button = Gtk.Button(child=line, tooltip_text=entry.title)
        button.add_css_class("calendar-agenda-row")
        button.set_cursor_from_name("pointer")
        button.connect("clicked", lambda _b: self._on_open(entry.note_id))
        return button
