"""The Updates page of the clock popover: what is waiting, and past updates."""

from datetime import date, datetime
from typing import Callable, Optional

from gi.repository import GLib, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr, trn

from ._changes import (
    FIX,
    NEW,
    OTHER,
    REBUILT,
    format_day,
    format_size,
    format_time,
    kind,
    needs_restart,
    versions,
)
from ._history import Batch, search
from ._parse import Update

ROWS_SHOWN = 5
BATCHES_SHOWN = 20
_GROUPS = (
    (NEW, tr("New versions"), "tabler-rocket-symbolic"),
    (FIX, tr("Small fixes"), "tabler-adjustments-symbolic"),
    (REBUILT, tr("Same version, rebuilt"), "tabler-stack-2-symbolic"),
)


def _label(text: str = "", css: str = "", wrap: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    if css:
        label.add_css_class(css)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(30)
    else:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


def _box(vertical: bool = False, spacing: int = 0) -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=spacing)


def _card() -> Gtk.Box:
    card = _box(vertical=True, spacing=4)
    card.add_css_class("calendar-card")
    return card


def _clear(box: Gtk.Box) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def package_row(update: Update) -> Gtk.Box:
    row = _box()
    row.add_css_class("uu-row")
    name = _label(update.name)
    name.set_hexpand(True)
    row.append(name)
    old, kept, changed = versions(update)
    for text, css in (
        (old, "uu-note"),
        (" → " if old else "", "uu-note"),
        (kept, "uu-note"),
        (changed, "uu-changed"),
    ):
        if text:
            label = _label(text, css)
            label.set_max_width_chars(14)
            if text == " → ":
                label.set_ellipsize(Pango.EllipsizeMode.NONE)
            row.append(label)
    full = f"{update.old} → {update.new}" if update.old else update.new
    row.set_tooltip_text(
        "\n".join(part for part in (update.name, full, update.source) if part)
    )
    return row


class UpdatesPage(Gtk.Stack):
    """
    Args:
        on_refresh: Called when the user asks for a new check.
        on_update: Called when the user asks to install the updates.
        add_cursor: Gives a widget the pointer cursor.
        list_height: Height in pixels after which the packages scroll.
    """

    def __init__(
        self,
        on_refresh: Callable[[], None],
        on_update: Callable[[], None],
        add_cursor: Callable[[Gtk.Widget], None],
        list_height: int,
    ):
        super().__init__()
        self.add_css_class("uu-page")
        self.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.set_transition_duration(150)
        self._add_cursor = add_cursor
        self._batches: list[Batch] = []
        self._shown = BATCHES_SHOWN
        self._list_height = max(80, list_height)
        self.add_named(self._build_pending(on_refresh, on_update), "pending")
        self.add_named(self._build_history(), "history")

    # ---- Building --------------------------------------------------------

    def _button(self, child, css: str, on_click, tooltip: str = "") -> Gtk.Button:
        button = Gtk.Button()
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

    def _scroller(self, child: Gtk.Widget) -> Gtk.ScrolledWindow:
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(self._list_height)
        scroller.set_vexpand(True)
        scroller.set_child(child)
        return scroller

    def _build_pending(self, on_refresh, on_update) -> Gtk.Box:
        page = _box(vertical=True, spacing=10)

        self.state_icon = Gtk.Image()
        self.state_icon.set_pixel_size(24)
        self.state_icon.set_visible(False)
        self.title = _label(tr("Checking for updates"), "uu-title")
        self.note = _label("", "uu-note", wrap=True)
        self.note.set_visible(False)
        texts = _box(vertical=True)
        texts.set_hexpand(True)
        texts.append(self.title)
        texts.append(self.note)
        self.spinner = Gtk.Spinner()
        self.refresh_stack = Gtk.Stack()
        self.refresh_stack.add_named(
            Gtk.Image.new_from_icon_name("tabler-refresh-symbolic"), "icon"
        )
        self.refresh_stack.add_named(self.spinner, "spinner")
        self.refresh_button = self._button(
            self.refresh_stack, "uu-icon-button", on_refresh, tr("Check again")
        )
        self.refresh_button.set_valign(Gtk.Align.CENTER)
        header = _box(spacing=10)
        header.append(self.state_icon)
        header.append(texts)
        header.append(self.refresh_button)
        page.append(header)

        self.groups = _box(vertical=True, spacing=8)
        page.append(self._scroller(self.groups))

        line = _box(spacing=10)
        line.append(Gtk.Image.new_from_icon_name("tabler-calendar-symbolic"))
        self.history_label = _label()
        self.history_label.set_hexpand(True)
        line.append(self.history_label)
        line.append(Gtk.Image.new_from_icon_name("tabler-chevron-right-symbolic"))
        self.history_button = self._button(line, "uu-line", self.open_history)
        self.history_button.add_css_class("calendar-card")
        self.history_button.set_visible(False)
        page.append(self.history_button)

        self.update_button = self._button(
            tr("Update everything"), "uu-update", on_update
        )
        self.update_button.set_visible(False)
        page.append(self.update_button)
        return page

    def _build_history(self) -> Gtk.Box:
        page = _box(vertical=True, spacing=10)
        header = _box(spacing=8)
        back = Gtk.Image.new_from_icon_name("tabler-chevron-left-symbolic")
        self.back_button = self._button(
            back, "uu-icon-button", self.close_history, tr("Back to the updates")
        )
        header.append(self.back_button)
        header.append(_label(tr("Update history"), "uu-title"))
        page.append(header)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(tr("Find a package"))
        self.search.connect("search-changed", lambda *_: self._search_changed())
        self.search.connect("stop-search", lambda *_: self.close_history())
        page.append(self.search)
        self.batches = _box(vertical=True, spacing=8)
        page.append(self._scroller(self.batches))
        return page

    # ---- Pending updates -------------------------------------------------

    def set_checking(self, checking: bool) -> None:
        self.refresh_button.set_sensitive(not checking)
        self.refresh_stack.set_visible_child_name("spinner" if checking else "icon")
        self.spinner.set_spinning(checking)

    def show_updates(
        self,
        details: list[tuple[str, list[Update]]],
        checked: Optional[datetime],
        failed: list[str],
        size: Optional[tuple[str, int]] = None,
    ) -> str:
        """
        Show the result of a check and return its title.
        Args:
            details: The updates of each package manager.
            checked: When the last good check was made, None if there was none.
            failed: The package managers that could not be checked now.
            size: A package manager and the bytes it has to download.
        """
        pending = [(name, updates) for name, updates in details if updates]
        count = sum(len(updates) for _, updates in pending)
        lost = bool(failed) and len(failed) == len(details)
        # Flatpak apps never ask for a restart, whatever their name is.
        restart = needs_restart(
            u.name for name, updates in pending if name != "Flatpak" for u in updates
        )
        summary = trn("{n} update", "{n} updates", count)
        time = format_time(checked, datetime.now()) if checked else ""

        icon = ""
        if lost:
            icon, title = "tabler-alert-triangle-symbolic", tr("Couldn't check")
            note = tr("Check your connection, then try again")
            if time:
                was = summary if count else tr("up to date")
                note = tr("Last good check at {time}: {was}", time=time, was=was)
        elif count:
            title = (
                f"{summary}, {tr('restart needed') if restart else tr('no restart')}"
            )
            parts = [tr("checked at {time}", time=time)]
            if size and size[1]:
                text = format_size(size[1])
                parts.insert(
                    0,
                    tr("{words} for {size}", words=text, size=size[0])
                    if len(pending) > 1
                    else text,
                )
            note = " · ".join(parts)
        else:
            icon, title = "tabler-check-symbolic", tr("You are up to date")
            note = tr("Checked at {time}", time=time)
        if failed and not lost:
            note += tr("\nCouldn't check {words}", words=", ".join(failed))
            if not count:
                icon, title = "tabler-alert-triangle-symbolic", tr("No updates found")

        self.state_icon.set_visible(bool(icon))
        if icon:
            self.state_icon.set_from_icon_name(icon)
        for css, on in (("uu-warn", "alert" in icon), ("uu-ok", "check" in icon)):
            (self.state_icon.add_css_class if on else self.state_icon.remove_css_class)(
                css
            )
        self.title.set_label(title)
        self.title.set_tooltip_text(
            tr("Restart after updating: {words}", words=", ".join(restart))
            if restart
            else None
        )
        self.set_note(note[:1].upper() + note[1:])
        self.update_button.set_visible(count > 0)
        self._fill_groups(pending)
        return title

    def set_note(self, text: str) -> None:
        self.note.set_label(text)
        self.note.set_visible(bool(text))

    def _fill_groups(self, pending: list[tuple[str, list[Update]]]) -> None:
        _clear(self.groups)
        everything = [u for _, updates in pending for u in updates]
        for wanted, title, icon in _GROUPS:
            self._add_group(title, icon, [u for u in everything if kind(u) == wanted])
        # Without the installed version there is nothing to compare.
        for name, updates in pending:
            rest = [u for u in updates if kind(u) == OTHER]
            self._add_group(name, "tabler-apps-symbolic", rest)

    def _add_group(self, title: str, icon: str, updates: list[Update]) -> None:
        if not updates:
            return
        updates = sorted(updates, key=lambda update: update.name.lower())
        card = _card()
        header = _box(spacing=10)
        header.append(Gtk.Image.new_from_icon_name(icon))
        name = _label(title, "uu-group")
        name.set_hexpand(True)
        header.append(name)
        header.append(_label(str(len(updates)), "uu-note"))
        card.append(header)
        if title == tr("Same version, rebuilt"):
            names = _label(", ".join(u.name for u in updates), "uu-note", wrap=True)
            names.set_tooltip_text(
                "\n".join(f"{u.name}: {u.old} → {u.new}" for u in updates[:30])
            )
            card.append(names)
        else:
            for update in updates:
                card.append(package_row(update))
        self.groups.append(card)

    # ---- History ---------------------------------------------------------

    def set_history(self, batches: list[Batch]) -> None:
        """Show ``batches``, the newest first. Without any, the line is hidden."""
        self._batches = batches
        self.history_button.set_visible(bool(batches))
        if batches:
            day = format_day(batches[0].when.date(), date.today())
            self.history_label.set_label(tr("Last updated {day}", day=day))
        if self.get_visible_child_name() == "history":
            self._fill_history()

    def open_history(self) -> None:
        self._shown = BATCHES_SHOWN
        self.search.set_text("")
        self._fill_history()
        self.set_visible_child_name("history")

    def close_history(self) -> None:
        self.set_visible_child_name("pending")

    def _search_changed(self) -> None:
        self._shown = BATCHES_SHOWN
        self._fill_history()

    def _show_older(self) -> None:
        self._shown += BATCHES_SHOWN
        self._fill_history()

    def _fill_history(self) -> None:
        _clear(self.batches)
        text = self.search.get_text().strip()
        found = search(self._batches, text)
        for index, batch in enumerate(found[: self._shown]):
            self.batches.append(self._batch_card(batch, bool(text) or index == 0, text))
        if not found:
            self.batches.append(
                _label(
                    tr("No update of “{words}” in the log", words=text),
                    "uu-note",
                    wrap=True,
                )
            )
        if len(found) > self._shown:
            self.batches.append(
                self._button(tr("Show older updates"), "uu-more", self._show_older)
            )

    def _batch_card(self, batch: Batch, is_open: bool, text: str) -> Gtk.Box:
        card = _card()
        moment = GLib.DateTime.new_from_unix_local(int(batch.when.timestamp()))
        year = "" if batch.when.year == date.today().year else " %Y"
        when = _label(moment.format(tr("%-d %B") + f"{year}, %H:%M"), "uu-group")
        note = trn("{n} package", "{n} packages", len(batch.updates))
        if needs_restart(u.name for u in batch.updates):
            note += tr(" · restart was needed")
        texts = _box(vertical=True)
        texts.set_hexpand(True)
        texts.append(when)
        if not text:
            texts.append(_label(note, "uu-note"))
        arrow = Gtk.Image()
        header = _box(spacing=8)
        header.append(texts)
        header.append(arrow)
        rows = _box(vertical=True, spacing=4)

        def add(first: int, last: int) -> None:
            for update in batch.updates[first:last]:
                rows.append(package_row(update))

        def show(visible: bool) -> None:
            if visible and rows.get_first_child() is None:
                add(0, ROWS_SHOWN)
                rest = len(batch.updates) - ROWS_SHOWN
                if rest > 0:

                    def show_rest() -> None:
                        rows.remove(more)
                        add(ROWS_SHOWN, len(batch.updates))

                    more = self._button(
                        tr("Show {rest} more", rest=rest), "uu-more", show_rest
                    )
                    rows.append(more)
            rows.set_visible(visible)
            side = "down" if visible else "right"
            arrow.set_from_icon_name(f"tabler-chevron-{side}-symbolic")

        card.append(
            self._button(header, "uu-batch", lambda: show(not rows.get_visible()))
        )
        card.append(rows)
        show(is_open)
        return card
