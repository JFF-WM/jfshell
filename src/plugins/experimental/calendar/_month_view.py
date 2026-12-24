"""The month grid of the calendar page: a title, two arrows and the days."""

from datetime import date
from typing import Callable, Mapping

from gi.repository import GLib, Gtk  # pyright: ignore



from src.shared.i18n import tr

from ._month import add_months, first_weekday, month_days


def local_format(day: date, pattern: str) -> str:
    """A date in the user's language, starting with a capital."""
    moment = GLib.DateTime.new_local(day.year, day.month, day.day, 12, 0, 0)
    text = (moment.format(pattern) if moment else "") or str(day)
    return text[:1].upper() + text[1:]


class MonthView(Gtk.Box):
    """
    Args:
        holidays: Called with a year, gives its holidays as ``{date: name}``.
        on_select: Called with the date the user picked.
    """

    def __init__(
        self,
        holidays: Callable[[int], Mapping[date, str]],
        on_select: Callable[[date], None],
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._holidays = holidays
        self._on_select = on_select
        self._first = first_weekday()
        self.today = self.selected = date.today()
        self.year, self.month = self.today.year, self.today.month
        self.note_days: dict = {}

        self.title = Gtk.Button(hexpand=True, halign=Gtk.Align.START)
        self.title.add_css_class("calendar-month-title")
        self.title.set_tooltip_text(tr("Back to today"))
        self.title.connect("clicked", lambda _b: self.go_to_today())
        header = Gtk.Box()
        header.append(self.title)
        for icon, tooltip, step in (
            ("go-previous-symbolic", tr("Previous month"), -1),
            ("go-next-symbolic", tr("Next month"), 1),
        ):
            arrow = Gtk.Button(icon_name=icon, tooltip_text=tooltip)
            arrow.add_css_class("calendar-month-arrow")
            arrow.connect("clicked", lambda _b, s=step: self.move(s))
            header.append(arrow)
        self.append(header)

        grid = Gtk.Grid(column_homogeneous=True, row_spacing=2, column_spacing=2)
        for column, day in enumerate(month_days(2024, 9, self._first)[:7]):
            name = Gtk.Label(label=local_format(day, "%a").lower())
            name.add_css_class("calendar-weekday")
            grid.attach(name, column, 0, 1, 1)
        self._cells = []
        for index in range(42):
            label = Gtk.Label(vexpand=True)
            dot = Gtk.Box(halign=Gtk.Align.CENTER)
            dot.add_css_class("calendar-dot")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(label)
            box.append(dot)
            cell = Gtk.Button(child=box)
            cell.add_css_class("calendar-day")
            cell.connect("clicked", self._on_clicked, index)
            grid.attach(cell, index % 7, index // 7 + 1, 1, 1)
            self._cells.append((cell, label))
        self.append(grid)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL
            | Gtk.EventControllerScrollFlags.DISCRETE
        )
        scroll.connect("scroll", lambda _c, _dx, dy: self.move(1 if dy > 0 else -1))
        self.add_controller(scroll)
        self.render()

    def move(self, step: int) -> bool:
        self.year, self.month = add_months(self.year, self.month, step)
        self.render()
        return True

    def select(self, day: date) -> None:
        self.selected = day
        self.year, self.month = day.year, day.month
        self.render()
        self._on_select(day)

    def go_to_today(self) -> None:
        self.today = date.today()
        self.select(self.today)

    def set_note_days(self, days: Mapping[date, int]) -> None:
        """Marks the days that have notes, given as ``{date: how many}``."""
        self.note_days = dict(days)
        self.render()

    def _on_clicked(self, _button, index: int) -> None:
        self.select(self._days[index])

    def render(self) -> None:
        self.title.set_label(local_format(date(self.year, self.month, 1), tr("%B %Y")))
        self._days = month_days(self.year, self.month, self._first)
        holidays = {
            day: name
            for year in {day.year for day in self._days}
            for day, name in self._holidays(year).items()
        }
        for day, (cell, label) in zip(self._days, self._cells):
            label.set_label(str(day.day))
            notes = self.note_days.get(day, 0)
            holiday = holidays.get(day, "")
            for css, on in (
                ("other", day.month != self.month),
                ("today", day == self.today),
                ("selected", day == self.selected and day != self.today),
                ("noted", bool(notes)),
                ("holiday", bool(holiday)),
            ):
                (cell.add_css_class if on else cell.remove_css_class)(css)
            facts = [holiday] if holiday else []
            if notes:
                facts.append(
                    tr("1 reminder")
                    if notes == 1
                    else tr("{notes} reminders", notes=notes)
                )
            cell.set_tooltip_text(" · ".join(facts) or None)
