"""The inside of the notes window: the list on the left, a page on the right."""

import os
import time

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # pyright: ignore

from src.shared.app_names import app_name
from src.shared.i18n import tr

from . import _notes_dates as dates
from . import _notes_text as notes_text
from ._notes_editor import NoteEditor
from ._notes_videos import is_video
from ._notes_format import (
    format_age,
    format_created,
    matches_query,
    reminder_summary,
    split_content,
)

ALL, TODO, TRASH = "all", "todo", "trash"
SAVE_DELAY_MS = 600
MESSAGE_SECONDS = 6
TAGS_SHOWN = 6
THUMB = 120, 84


def load_texture(path, width, height, upscale=True):
    """A texture fitting ``width`` x ``height``, or None if unreadable."""
    try:
        info, real_width, real_height = GdkPixbuf.Pixbuf.get_file_info(path)
        if info is None:
            return None
        if not upscale and real_width <= width and real_height <= height:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
        else:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, width, height, True)
        return Gdk.Texture.new_for_pixbuf(pixbuf.apply_embedded_orientation())
    except GLib.Error:
        return None


def tabler(name, size=17):
    image = Gtk.Image.new_from_icon_name(f"tabler-{name}-symbolic")
    image.set_pixel_size(size)
    return image


def label(text="", *classes, wrap=False):
    widget = Gtk.Label(label=text, xalign=0)
    if wrap:
        widget.set_wrap(True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    else:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    for name in classes:
        widget.add_css_class(name)
    return widget


def make_button(text, on_click, icon=None, tooltip=None, css="notes-button"):
    button = Gtk.Button(focus_on_click=False, valign=Gtk.Align.CENTER)
    button.add_css_class(css)
    if icon and text:
        box = Gtk.Box(spacing=7)
        box.append(tabler(icon, 16))
        box.append(Gtk.Label(label=text))
        button.set_child(box)
    elif icon:
        button.set_child(tabler(icon))
        button.add_css_class("icon")
    else:
        button.set_label(text)
    if tooltip:
        button.set_tooltip_text(tooltip)
        button.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
    button.connect("clicked", lambda _: on_click())
    return button


def set_class(widget, name, on):
    (widget.add_css_class if on else widget.remove_css_class)(name)


def play_mark(size=18):
    """The round mark in the middle of a video's picture."""
    mark = tabler("player-play", size)
    mark.add_css_class("notes-play")
    mark.set_halign(Gtk.Align.CENTER)
    mark.set_valign(Gtk.Align.CENTER)
    mark.set_can_target(False)
    return mark


def clear(box):
    while child := box.get_first_child():
        box.remove(child)


def popup(parent, content):
    """Opens a popover below ``parent`` and returns it."""
    popover = Gtk.Popover(child=content)
    popover.set_parent(parent)
    popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
    popover.popup()
    return popover


class Page:
    """The note that is written on. A draft has no number until it is stored."""

    def __init__(self, note_id=None):
        self.note_id = note_id


def title_of(note):
    """The title, else the first words."""
    title = split_content(note.content)[1]
    return title or notes_text.preview(note.description) or tr("Untitled")


def reminder_words(note, now=None):
    """When the note reminds, in words."""
    if note.snooze_at and note.snooze_at == note.next_reminder:
        return tr("Again ") + dates.describe(note.snooze_at, "", now)
    if not note.reminds:
        return ""
    if note.repeat or note.remind_remaining == 1:
        return dates.describe(note.remind_at, note.repeat, now)
    return reminder_summary(
        note.remind_at, note.remind_interval, note.remind_remaining, now
    )


def reminder_fields(found):
    """What to store for a date that was found in a text."""
    monthly = found.repeat == dates.MONTHLY
    return {
        "remind_at": found.at,
        "remind_remaining": 1,
        "remind_interval": time.localtime(found.at).tm_mday if monthly else 0,
        "repeat": found.repeat,
        "snooze_at": 0,
    }


NO_REMINDER = {
    "remind_at": 0,
    "remind_remaining": 0,
    "remind_interval": 0,
    "repeat": "",
    "snooze_at": 0,
}


class ReminderPicker(Gtk.Box):
    """Common times, a field that understands words, and how often."""

    def __init__(self, on_set, now=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.add_css_class("notes-menu")
        self._on_set = on_set
        self._repeat = ""
        self._found = None

        self.entry = Gtk.Entry(placeholder_text=tr("friday 15h, tomorrow, in 20 min"))
        self.entry.connect("changed", self._read)
        self.entry.connect("activate", lambda _: self._set())
        self.append(self.entry)

        grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        moment = time.localtime(now)
        evening = tr("today 20:00") if moment.tm_hour < 19 else tr("tomorrow 20:00")
        for place, (words, text) in enumerate(
            (
                (tr("In 1 hour"), tr("in 1 hour")),
                (
                    tr("This evening")
                    if moment.tm_hour < 19
                    else tr("Tomorrow evening"),
                    evening,
                ),
                (tr("Tomorrow 9:00"), tr("tomorrow 9:00")),
                (tr("In a week"), tr("in 1 week")),
            )
        ):
            button = make_button(words, lambda t=text: self.entry.set_text(t))
            button.set_hexpand(True)
            grid.attach(button, place % 2, place // 2, 1, 1)
        self.append(grid)

        often = Gtk.Box(spacing=5, homogeneous=True)
        self._often = {}
        for repeat, words in (
            ("", tr("Once")),
            (dates.DAILY, tr("Daily")),
            (dates.WEEKLY, tr("Weekly")),
            (dates.MONTHLY, tr("Monthly")),
        ):
            button = make_button(words, lambda r=repeat: self._choose(r))
            self._often[repeat] = button
            often.append(button)
        self.append(often)

        self.set_button = make_button(tr("Set"), self._set, "bell", css="notes-go")
        self.append(self.set_button)
        self._choose("")

    def _choose(self, repeat):
        self._repeat = repeat
        for name, button in self._often.items():
            set_class(button, "on", name == repeat)
        self._show()

    def _read(self, _entry):
        self._found = dates.find_date(self.entry.get_text())
        if self._found and self._found.repeat:
            self._choose(self._found.repeat)
        self._show()

    def _show(self):
        found = self._found
        self.set_button.set_sensitive(found is not None)
        words = dates.describe(found.at, self._repeat) if found else tr("Choose a time")
        self.set_button.get_child().get_last_child().set_label(words)

    def _set(self):
        if self._found:
            found = dates.Found(self._found.at, self._repeat, 0, 0, True)
            self._on_set(reminder_fields(found))


class NotesWindow(Gtk.Box):
    """``actions`` is the plugin, which stores what is changed here."""

    def __init__(self, actions):
        super().__init__()
        self.add_css_class("notes-box")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.actions = actions
        self.notes = []
        self.trash = []
        self.kind = ALL
        # The note on the page; None for one that isn't stored yet
        self.note_id = None
        self.draft = False
        # Fields of a draft that were chosen before it was stored
        self.draft_fields = {}
        # Images and videos, by their names
        self.images = []
        self.page = self._stored_page = Page()
        self._dirty = False
        self._save_source = None
        self._message_source = None
        self._undo = None
        self._filling = False
        # Dates that were in the text already, or that the user refused
        self._seen = set()
        # The words the reminder was set from while writing
        self._from_text = None
        self._suggested = None

        self.append(self._build_side())
        right = Gtk.Overlay(hexpand=True)
        self.pages = Gtk.Stack()
        self.pages.add_named(self._build_note(), "note")
        self.pages.add_named(self._build_todo(), "todo")
        self.pages.add_named(self._build_trashed(), "trashed")
        self.pages.add_named(self._build_image(), "image")
        self.pages.add_named(self._build_empty(), "empty")
        right.set_child(self.pages)
        right.add_overlay(self._build_message())
        self.append(right)

    # Building

    def _build_side(self):
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        side.add_css_class("notes-side")
        side.set_size_request(296, -1)
        top = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry(placeholder_text=tr("Search"), hexpand=True)
        self.search.add_css_class("notes-search")
        self.search.connect("search-changed", lambda _: self._refilter())
        top.append(self.search)
        top.append(
            make_button("", self.new_note, "plus", tr("New note (Ctrl+N)"), "notes-go")
        )
        top.append(
            make_button(
                "", self.actions.open_glance, "layout-dashboard", tr("Overview")
            )
        )
        side.append(top)

        self.filters = Gtk.Box(spacing=5)
        self.filters.add_css_class("notes-filters")
        scroll = Gtk.ScrolledWindow(
            child=self.filters, vscrollbar_policy=Gtk.PolicyType.NEVER
        )
        scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        wheel = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL
        )

        def sideways(_controller, _dx, dy):
            move = scroll.get_hadjustment()
            move.set_value(move.get_value() + dy * 40)
            return True

        wheel.connect("scroll", sideways)
        scroll.add_controller(wheel)
        side.append(scroll)

        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("notes-list")
        self.listbox.set_filter_func(self._is_shown)
        self.listbox.set_header_func(self._set_header)
        self.listbox.connect("row-selected", self._on_row_selected)
        self.list_scroll = Gtk.ScrolledWindow(
            child=self.listbox, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER
        )
        side.append(self.list_scroll)
        side.set_hexpand(False)
        return side

    def _close_button(self):
        return make_button("", self.actions.close_dialog, "x", tr("Close (Esc)"))

    def _build_note(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.add_css_class("notes-page")

        header = Gtk.Box(spacing=6)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.title = Gtk.Entry(placeholder_text=tr("Title"), hexpand=True)
        self.title.add_css_class("notes-title")
        self.title.connect("changed", self._on_edited)
        self.title.connect("activate", lambda _: self.editor.grab_focus())
        self.about = label("", "notes-dim")
        words.append(self.title)
        words.append(self.about)
        header.append(words)
        self.pin_button = make_button("", self._toggle_pin, "pin", tr("Pin"))
        self.app_button = make_button(
            "", self._choose_app, "app-window", tr("Show it when an app opens")
        )
        for button in (
            self.pin_button,
            self.app_button,
            make_button("", self.copy_note, "copy", tr("Copy the text")),
            make_button("", self.trash_note, "trash", tr("Move to the trash")),
            self._close_button(),
        ):
            button.set_valign(Gtk.Align.START)
            header.append(button)
        page.append(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.editor = NoteEditor(self._on_edited)
        self.editor.add_css_class("notes-text")
        body.append(self.editor)
        self.image_strip = Gtk.Box(spacing=8)
        self.image_scroll = Gtk.ScrolledWindow(
            child=self.image_strip,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
        )
        body.append(self.image_scroll)
        scroll = Gtk.ScrolledWindow(
            child=body, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER
        )
        page.append(scroll)

        state = Gtk.Box(spacing=8)
        self.reminder_chip = Gtk.Box(spacing=6)
        self.reminder_chip.add_css_class("notes-reminder")
        self.reminder_chip.append(tabler("bell", 15))
        self.reminder_label = label()
        self.reminder_chip.append(self.reminder_label)
        self.reminder_chip.append(
            make_button("", self._remove_reminder, "x", tr("Remove the reminder"))
        )
        self.suggestion = make_button("", self._take_suggestion, css="notes-suggestion")
        self.saved = label("", "notes-dim")
        self.saved.set_hexpand(True)
        self.saved.set_xalign(1)
        for widget in (self.reminder_chip, self.suggestion, self.saved):
            state.append(widget)
        page.append(state)

        tools = Gtk.Box(spacing=6)
        self.remind_button = make_button(
            tr("Remind"), self._open_reminder, "bell", tr("Set a reminder")
        )
        for button in (
            make_button(
                tr("List"),
                self.editor.toggle_list,
                "checkbox",
                tr("Checklist (Ctrl+L)"),
            ),
            self.remind_button,
            make_button(
                tr("Screenshot"),
                self.actions.capture,
                "screenshot",
                tr("Add an area of the screen"),
            ),
            make_button(
                tr("Record"),
                self.actions.record,
                "video",
                tr("Record the screen into this note"),
            ),
            make_button(
                tr("Files"),
                self.actions.choose_images,
                "photo",
                tr("Add images or videos"),
            ),
        ):
            tools.append(button)
        self.clip_button = make_button(
            tr("Clipboard"),
            self._open_clipboard,
            "clipboard",
            tr("Add something you copied"),
        )
        tools.append(self.clip_button)
        page.append(tools)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect(
            "drop", lambda _t, files, _x, _y: self.actions.add_files(files.get_files())
        )
        page.add_controller(drop)
        return page

    def _page_header(self, title, subtitle=""):
        header = Gtk.Box(spacing=6)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        big = label(title, "notes-heading")
        small = label(subtitle, "notes-dim")
        words.append(big)
        words.append(small)
        header.append(words)
        header.append(self._close_button())
        return header, big, small

    def _build_todo(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.add_css_class("notes-page")
        header, _, self.todo_about = self._page_header(tr("To do"))
        page.append(header)
        self.todo_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.append(
            Gtk.ScrolledWindow(
                child=self.todo_box,
                vexpand=True,
                hscrollbar_policy=Gtk.PolicyType.NEVER,
            )
        )
        return page

    def _build_trashed(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.add_css_class("notes-page")
        header, self.trashed_title, self.trashed_about = self._page_header("")
        page.append(header)
        self.trashed_text = label("", wrap=True)
        self.trashed_text.set_valign(Gtk.Align.START)
        page.append(
            Gtk.ScrolledWindow(
                child=self.trashed_text,
                vexpand=True,
                hscrollbar_policy=Gtk.PolicyType.NEVER,
            )
        )
        buttons = Gtk.Box(spacing=8)
        buttons.append(
            make_button(tr("Put back"), self._restore, "restore", css="notes-go")
        )
        self.empty_trash_button = make_button(
            tr("Empty the trash"), self._ask_empty, "trash"
        )
        buttons.append(self.empty_trash_button)
        page.append(buttons)
        return page

    def _build_image(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.add_css_class("notes-page")
        self.viewer = Gtk.Picture(
            vexpand=True, hexpand=True, content_fit=Gtk.ContentFit.SCALE_DOWN
        )
        page.append(self.viewer)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        buttons.append(
            make_button(
                tr("Open"),
                lambda: self.actions.open_file(self._viewed),
                "external-link",
            )
        )
        buttons.append(
            make_button(tr("Back"), self.leave_image, "chevron-left", css="notes-go")
        )
        page.append(buttons)
        return page

    def _build_empty(self):
        page = Gtk.Overlay()
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        box.append(tabler("note", 46))
        self.empty_label = Gtk.Label(justify=Gtk.Justification.CENTER)
        box.append(self.empty_label)
        self.empty_button = make_button(
            tr("New note"), self.new_note, "plus", css="notes-go"
        )
        self.empty_button.set_halign(Gtk.Align.CENTER)
        box.append(self.empty_button)
        page.set_child(box)
        close = self._close_button()
        close.set_halign(Gtk.Align.END)
        close.set_valign(Gtk.Align.START)
        close.set_margin_top(16)
        close.set_margin_end(18)
        page.add_overlay(close)
        return page

    def _build_message(self):
        self.message = Gtk.Box(
            spacing=10,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.END,
            visible=False,
        )
        self.message.add_css_class("notes-message")
        self.message_label = label("", wrap=True)
        self.message.append(self.message_label)
        self.undo_button = make_button(tr("Undo"), self._run_undo, css="notes-undo")
        self.message.append(self.undo_button)
        return self.message

    # Telling

    def say(self, text, undo=None):
        """A line at the bottom; ``undo()`` gives it an Undo button."""
        self._undo = undo
        self.message_label.set_label(text)
        self.undo_button.set_visible(undo is not None)
        self.message.set_visible(True)
        if self._message_source is not None:
            GLib.source_remove(self._message_source)
        self._message_source = GLib.timeout_add_seconds(MESSAGE_SECONDS, self._hide)

    def _hide(self):
        self._message_source = None
        self._undo = None
        self.message.set_visible(False)
        return False

    def _run_undo(self):
        undo = self._undo
        if self._message_source is not None:
            GLib.source_remove(self._message_source)
        self._hide()
        if undo:
            undo()

    # The list

    def note(self):
        """The stored note on the page."""
        return next((n for n in self.notes if n.id == self.note_id), None)

    def update(self, notes, trash):
        """Takes a fresh list. What is being written stays as it is."""
        self.notes, self.trash = notes, trash
        self._draw_filters()
        self._draw_list()
        if self.kind == TODO:
            self._draw_todo()
        note = self.note()
        page = self.pages.get_visible_child_name()
        if page == "image":
            return
        if page == "note" and (self.draft or note is not None):
            if note is not None and not self._dirty:
                self._refresh_page(note)
            return
        self._show_selected()

    def open_note(self, note_id):
        """Shows a note, whatever was chosen before."""
        self.save_now()
        self.kind = ALL
        self.search.set_text("")
        self.draft = False
        self.note_id = note_id
        self._draw_filters()
        self._draw_list()
        if self.note() is not None:
            self._show_note(self.note())

    def choose(self, kind):
        self.save_now()
        self.kind = kind
        self.draft = False
        self._draw_filters()
        self._draw_list()
        if kind == TODO:
            self._draw_todo()
            self.pages.set_visible_child_name("todo")
        else:
            self._show_selected()

    def _draw_filters(self):
        clear(self.filters)
        open_items = sum(
            not item.done
            for note in self.notes
            for item in notes_text.items(note.description)
        )
        pairs = [(split_content(n.content)[1], n.description) for n in self.notes]
        chips = [
            (ALL, tr("All")),
            (
                TODO,
                tr("To do {open_items}", open_items=open_items)
                if open_items
                else tr("To do"),
            ),
        ]
        chips += [(f"#{t}", f"#{t}") for t in notes_text.common_tags(pairs, TAGS_SHOWN)]
        if self.trash or self.kind == TRASH:
            chips.append((TRASH, tr("Trash")))
        if self.kind not in [kind for kind, _ in chips]:
            self.kind = ALL
        for kind, words in chips:
            button = make_button(words, lambda k=kind: self.choose(k), css="notes-filter")
            set_class(button, "on", kind == self.kind)
            self.filters.append(button)

    def _draw_list(self):
        self._filling = True
        scroll = self.list_scroll.get_vadjustment().get_value()
        self.listbox.remove_all()
        target = self.actions.target_app()
        chosen = None
        for note in self.trash if self.kind == TRASH else self._ordered(target):
            row = self._row(note, target)
            self.listbox.append(row)
            if note.id == self.note_id and not self.draft:
                chosen = row
        self.listbox.select_row(chosen)
        self._filling = False
        GLib.idle_add(
            lambda: (self.list_scroll.get_vadjustment().set_value(scroll), False)[1]
        )

    def _ordered(self, target):
        """Notes of the app the user came from stand first."""
        return sorted(self.notes, key=lambda n: self._group(n, target)[0])

    def _group(self, note, target):
        if self.kind == TRASH:
            return 0, tr("Trash")
        if target and note.app == target:
            return 0, tr("With {app_name}", app_name=app_name(target))
        if note.pinned:
            return 1, tr("Pinned")
        days = (
            time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
            - note.updated
        ) / 86400
        for order, (limit, words) in enumerate(
            ((0, tr("Today")), (6, tr("This week")))
        ):
            if days <= limit:
                return 2 + order, words
        return 4, tr("Earlier")

    def _row(self, note, target):
        row = Gtk.ListBoxRow()
        row.note = note
        row.group = self._group(note, target)[1]
        row.add_css_class("notes-row")
        box = Gtk.Box(spacing=10)
        if note.files:
            texture = load_texture(self.actions.picture_path(note.files[0]), 72, 72)
            if texture is not None:
                picture = Gtk.Picture(
                    paintable=texture, content_fit=Gtk.ContentFit.COVER, can_shrink=True
                )
                # A wide picture must not take the room of the words.
                frame = Gtk.ScrolledWindow(
                    child=picture,
                    hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                    vscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                    can_target=False,
                    valign=Gtk.Align.CENTER,
                )
                frame.set_size_request(36, 36)
                frame.set_overflow(Gtk.Overflow.HIDDEN)
                frame.add_css_class("notes-row-image")
                box.append(frame)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        words.append(label(title_of(note), "notes-row-title"))
        words.append(label(self._facts(note), "notes-dim"))
        box.append(words)
        if note.next_reminder and self.kind != TRASH:
            bell = tabler("bell", 15)
            bell.add_css_class("notes-bell")
            box.append(bell)
        row.set_child(box)
        return row

    def _facts(self, note):
        """The second line: the reminder, the list, the first words, the age."""
        if note.trashed:
            return tr("Deleted {words}", words=format_age(note.trashed).lower())
        facts = []
        if note.next_reminder:
            facts.append(reminder_words(note))
        items = notes_text.items(note.description)
        if items:
            facts.append(
                tr(
                    "{count} of {count2} done",
                    count=sum(i.done for i in items),
                    count2=len(items),
                )
            )
        elif not facts and split_content(note.content)[1]:
            facts.append(notes_text.preview(note.description))
        if len([fact for fact in facts if fact]) < 2:
            facts.append(format_age(note.updated))
        return " · ".join(fact for fact in facts if fact)

    def _set_header(self, row, before):
        if before is not None and before.group == row.group:
            row.set_header(None)
        else:
            row.set_header(label(row.group, "notes-group"))

    def _is_shown(self, row):
        note = row.note
        title = split_content(note.content)[1]
        if self.kind.startswith("#"):
            if self.kind[1:] not in notes_text.tags(title, note.description):
                return False
        elif self.kind == TODO and not any(
            not item.done for item in notes_text.items(note.description)
        ):
            return False
        query = self.search.get_text().strip()
        body = "\n".join(
            [note.description, app_name(note.app), *note.words.values()]
        )
        return matches_query(query, title, body)

    def _rows(self):
        rows, row = [], self.listbox.get_row_at_index(0)
        while row is not None:
            if self._is_shown(row):
                rows.append(row)
            row = self.listbox.get_row_at_index(row.get_index() + 1)
        return rows

    def _refilter(self):
        self.listbox.invalidate_filter()
        self.listbox.invalidate_headers()
        rows = self._rows()
        if self.search.get_text() and self.listbox.get_selected_row() not in rows:
            self.listbox.select_row(rows[0] if rows else None)

    def move(self, step):
        rows = self._rows()
        if rows:
            row = self.listbox.get_selected_row()
            place = rows.index(row) + step if row in rows else 0
            self.listbox.select_row(rows[max(0, min(len(rows) - 1, place))])

    def _on_row_selected(self, _listbox, row):
        if self._filling or row is None:
            return
        if self.kind == TRASH:
            self.note_id = row.note.id
            self._show_trashed(row.note)
        elif row.note.id != self.note_id or self.draft or (
            self.pages.get_visible_child_name() != "note"
        ):
            self.save_now()
            self.draft = False
            self.note_id = row.note.id
            self._show_note(self.note() or row.note)

    def _show_selected(self):
        """The chosen note if it is in the list, else the first one."""
        if self.kind == TODO:
            self.pages.set_visible_child_name("todo")
            return
        rows = self._rows()
        row = self.listbox.get_selected_row()
        if row not in rows:
            row = rows[0] if rows else None
        if row is None:
            self.note_id = None
            self._show_empty()
            return
        self._filling = True
        self.listbox.select_row(row)
        self._filling = False
        self.note_id = row.note.id
        if self.kind == TRASH:
            self._show_trashed(row.note)
        else:
            self._show_note(row.note)

    def _show_empty(self):
        trash = self.kind == TRASH
        self.empty_label.set_label(
            tr("The trash is empty") if trash else tr("Write something down")
        )
        self.empty_button.set_visible(not trash)
        self.pages.set_visible_child_name("empty")

    # The note page

    def new_note(self, app=""):
        """An empty page. It is stored once something is written."""
        self.save_now()
        if self.kind in (TODO, TRASH):
            self.kind = ALL
            self._draw_filters()
            self._draw_list()
        tag = f" {self.kind}" if self.kind.startswith("#") else ""
        self.draft, self.note_id = True, None
        self.draft_fields = {"app": app} if app else {}
        self._filling = True
        self.listbox.select_row(None)
        self.title.set_text("")
        self.editor.load(tag.strip() and f"\n{tag.strip()}")
        self._filling = False
        self.images = []
        self._start_page("")
        self._show_facts(None)
        self.pages.set_visible_child_name("note")
        self.title.grab_focus()

    def _show_note(self, note):
        self._filling = True
        title = split_content(note.content)[1]
        self.title.set_text(title)
        self.editor.load(note.description)
        self._filling = False
        self.images = list(note.files)
        self._start_page(f"{title}\n{self.editor.shown()}")
        self._show_facts(note)
        self.pages.set_visible_child_name("note")

    def _start_page(self, text):
        self._dirty = False
        self.page = Page(None if self.draft else self.note_id)
        self._from_text = None
        self._suggested = None
        found = dates.find_date(text) if text.strip() else None
        self._seen = {text[found.start : found.end].lower()} if found else set()
        self.saved.set_label("")
        self._draw_images()
        note = None if self.draft else self.note()
        self._mark_date(found if self._fields(note)["remind_at"] else None)

    def _refresh_page(self, note):
        """The parts of the page that change without the user writing."""
        if tuple(self.images) != note.files:
            self.images = list(note.files)
            self._draw_images()
        if self.editor.stored().rstrip() != note.description.rstrip():
            # Done on a notification ticks an item
            self.editor.load(note.description)
        self._show_facts(note)

    def _fields(self, note):
        """Reminder, pin and app, of a stored note or of a draft."""
        names = (*NO_REMINDER, "pinned", "app")
        if note is None:
            empty = {**NO_REMINDER, "pinned": False, "app": ""}
            return {**empty, **self.draft_fields}
        return {name: getattr(note, name) for name in names}

    def _show_facts(self, note):
        fields = self._fields(note)
        set_class(self.pin_button, "on", fields["pinned"])
        self.pin_button.set_tooltip_text(tr("Unpin") if fields["pinned"] else tr("Pin"))
        set_class(self.app_button, "on", bool(fields["app"]))
        about = []
        if note is None:
            about.append(tr("New note"))
            words = (
                dates.describe(fields["remind_at"], fields["repeat"])
                if fields["remind_at"]
                else ""
            )
        else:
            stamp = split_content(note.content)[0]
            about.append(
                tr("Created {created}", created=format_created(stamp)) if stamp else ""
            )
            words = reminder_words(note)
        if fields["app"]:
            about.append(
                tr("Shows up with {app_name}", app_name=app_name(fields["app"]))
            )
        self.about.set_label(" · ".join(part for part in about if part))
        self.reminder_chip.set_visible(bool(words))
        self.reminder_label.set_label(words)
        found = None if words else self._suggested
        self.suggestion.set_visible(found is not None)
        if found:
            self.suggestion.set_label(
                tr(
                    "Remind me {describe}?",
                    describe=dates.describe(found.at, found.repeat),
                )
            )
        self.remind_button.set_visible(not words)

    def _on_edited(self, *_):
        if self._filling:
            return
        self._dirty = True
        self.saved.set_label("")
        if self._save_source is not None:
            GLib.source_remove(self._save_source)
        self._save_source = GLib.timeout_add(SAVE_DELAY_MS, self._on_pause)

    def _on_pause(self):
        self._save_source = None
        self._read_date()
        self.save_now()
        return False

    def is_blank(self):
        text = self.editor.shown().strip()
        # Boxes without words are no list yet.
        text = text if notes_text.preview(self.editor.stored()) else ""
        only_tag = self.kind.startswith("#") and text == self.kind
        return not self.title.get_text().strip() and not self.images and (
            not text or (self.draft and only_tag)
        )

    def save_now(self):
        """Hands what was written to the plugin."""
        if self._save_source is not None:
            GLib.source_remove(self._save_source)
            self._save_source = None
        if not self._dirty or (self.draft and self.is_blank()):
            return
        self._dirty = False
        if self.draft:
            self._stored_page = self.page
        self.actions.save_note(
            None if self.draft else self.note_id,
            self.title.get_text().strip(),
            self.editor.stored().rstrip(),
            tuple(self.images),
            dict(self.draft_fields) if self.draft else {},
        )

    def on_saved(self, note_id, was_draft):
        """The plugin has stored it."""
        if was_draft:
            self._stored_page.note_id = note_id
        if was_draft and self.draft:
            self.draft, self.note_id, self.draft_fields = False, note_id, {}
        if note_id == self.note_id and not self._dirty:
            self.saved.set_label(tr("Saved"))

    def change(self, **fields):
        """Stores reminder, pin or app of the note on the page."""
        if self.draft:
            self.draft_fields.update(fields)
            self._dirty = not self.is_blank()
            self._show_facts(None)
            self.save_now()
        elif self.note_id is not None:
            self.actions.update_note(self.note_id, **fields)

    # Dates in the text

    def _whole(self):
        return f"{self.title.get_text()}\n{self.editor.shown()}"

    def _mark_date(self, found):
        ahead = len(self.title.get_text()) + 1
        in_text = found is not None and found.start >= ahead
        self.editor.mark_date(
            (found.start - ahead, found.end - ahead) if in_text else None
        )

    def _read_date(self):
        """A date that is written sets the reminder; one that was there, or
        that can mean something else, only offers it."""
        text = self._whole()
        found = dates.find_date(text)
        words = text[found.start : found.end].lower() if found else None
        note = None if self.draft else self.note()
        self._suggested = None
        if self._from_text is not None:
            if found is None:
                self._from_text = None
                self.change(**NO_REMINDER)
            elif words != self._from_text and found.sure:
                self._from_text = words
                self.change(**reminder_fields(found))
        elif found and words not in self._seen:
            if found.sure and not self._fields(note)["remind_at"]:
                self._from_text = words
                self.change(**reminder_fields(found))
            else:
                self._suggested = found
        reminds = self._from_text is not None or self._fields(note)["remind_at"]
        self._mark_date(
            found if found and (self._suggested or found.sure and reminds) else None
        )
        self._show_facts(note)

    def _take_suggestion(self):
        if self._suggested:
            fields = reminder_fields(self._suggested)
            self._suggested = None
            self.change(**fields)

    def _remove_reminder(self):
        found = dates.find_date(self._whole())
        if found:
            self._seen.add(self._whole()[found.start : found.end].lower())
        self._from_text = self._suggested = None
        self._mark_date(None)
        self.change(**NO_REMINDER)

    def _open_reminder(self):
        def chosen(fields):
            popover.popdown()
            self._from_text = None
            self.change(**fields)

        picker = ReminderPicker(chosen)
        popover = popup(self.remind_button, picker)
        picker.entry.grab_focus()

    # Pin, app, copy, trash

    def _toggle_pin(self):
        note = None if self.draft else self.note()
        self.change(pinned=not self._fields(note)["pinned"])

    def _choose_app(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        box.add_css_class("notes-menu")
        current = self._fields(None if self.draft else self.note())["app"]

        def choose(app):
            popover.popdown()
            self.change(app=app)

        apps = self.actions.open_apps()
        if current and current not in apps:
            apps.append(current)
        box.append(label(tr("Show this note when it opens"), "notes-dim"))
        for app in apps:
            button = make_button(
                app_name(app), lambda a=app: choose("" if a == current else a)
            )
            set_class(button, "on", app == current)
            button.set_halign(Gtk.Align.FILL)
            box.append(button)
        if not apps:
            box.append(label(tr("Open the app first, then choose it here")))
        elif current:
            box.append(make_button(tr("No app"), lambda: choose("")))
        popover = popup(self.app_button, box)

    def copy_note(self):
        parts = (self.title.get_text().strip(), self.editor.stored().strip())
        self.actions.copy_text("\n".join(part for part in parts if part))
        self.say(tr("Copied"))

    def trash_note(self):
        if self.draft:
            self._dirty = False
            self.draft = False
            self._show_selected()
            return
        if self.note_id is not None:
            self.save_now()
            note_id, self.note_id = self.note_id, None
            self.pages.set_visible_child_name("empty")
            self.actions.trash_notes([note_id])

    def _show_trashed(self, note):
        self.trashed_title.set_label(title_of(note))
        days = self.actions.trash_days()
        self.trashed_about.set_label(
            tr(
                "Deleted {words}, kept for {days} days",
                words=format_age(note.trashed).lower(),
                days=days,
            )
        )
        self.trashed_text.set_label(notes_text.to_shown(note.description))
        self.pages.set_visible_child_name("trashed")

    def _restore(self):
        if self.note_id is not None:
            note_id, self.note_id = self.note_id, None
            self.actions.restore_notes([note_id])

    def _ask_empty(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("notes-menu")
        count = len(self.trash)
        box.append(
            label(
                tr("Delete {count} notes for good?", count=count)
                if count > 1
                else tr("Delete it for good?")
            )
        )

        def empty():
            popover.popdown()
            self.note_id = None
            self.actions.empty_trash()

        box.append(make_button(tr("Delete"), empty, "trash"))
        popover = popup(self.empty_trash_button, box)

    # Images

    def add_image(self, name):
        self.images.append(name)
        self._draw_images()
        self._on_edited()

    def _remove_image(self, name):
        self.images.remove(name)
        self._draw_images()
        self._on_edited()

    def _draw_images(self):
        clear(self.image_strip)
        for name in self.images:
            video = is_video(name)
            texture = load_texture(self.actions.picture_path(name), *THUMB)
            if texture is not None:
                picture = Gtk.Picture(paintable=texture, can_shrink=False)
            else:
                picture = tabler("video" if video else "photo", 34)
                picture.set_size_request(*THUMB)
            if video:
                picture = self._with_length(picture, name)
            thumb = Gtk.Button(child=picture, sensitive=video or texture is not None)
            thumb.add_css_class("notes-thumb")
            thumb.set_tooltip_text(tr("Play") if video else tr("View"))
            path = self.actions.image_path(name)
            show = self.actions.open_file if video else self._view
            thumb.connect("clicked", lambda _, s=show, p=path: s(p))
            remove = make_button(
                "",
                lambda n=name: self._remove_image(n),
                "x",
                tr("Remove the video") if video else tr("Remove the image"),
            )
            remove.add_css_class("notes-thumb-remove")
            remove.set_halign(Gtk.Align.END)
            remove.set_valign(Gtk.Align.START)
            overlay = Gtk.Overlay(child=thumb)
            overlay.add_overlay(remove)
            self.image_strip.append(overlay)
        self.image_scroll.set_visible(bool(self.images))

    def _with_length(self, picture, name):
        overlay = Gtk.Overlay(child=picture)
        overlay.add_overlay(play_mark())
        words = self.actions.video_length(name)
        if words:
            length = Gtk.Label(
                label=words, halign=Gtk.Align.START, valign=Gtk.Align.END
            )
            length.add_css_class("notes-length")
            overlay.add_overlay(length)
        return overlay

    def pictures_changed(self):
        """There is more to show of a video."""
        if any(map(is_video, self.images)):
            self._draw_images()
        self._draw_list()

    def _view(self, path):
        texture = load_texture(path, 1600, 1600, upscale=False)
        if texture is not None:
            self._viewed = path
            self.viewer.set_paintable(texture)
            self.pages.set_visible_child_name("image")

    def leave_image(self):
        """Back to the note; False when no image was open."""
        if self.pages.get_visible_child_name() != "image":
            return False
        self.pages.set_visible_child_name("note")
        return True

    # The clipboard

    def _open_clipboard(self):
        def show(clips):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            box.add_css_class("notes-menu")
            for words, content, paths in clips:

                def add(c=content, p=paths):
                    popover.popdown()
                    self.insert(c, p)

                button = make_button("", add)
                line = label(words)
                line.set_max_width_chars(38)
                button.set_child(line)
                box.append(button)
            if not clips:
                box.append(label(tr("Nothing copied yet")))
            popover = popup(self.clip_button, box)

        self.actions.recent_copies(show)

    def insert(self, text, paths=()):
        """Adds something copied: images as images, the rest as text."""
        images = [path for path in paths if self.actions.add_image_file(path)]
        if images:
            return
        buffer = self.editor.get_buffer()
        start = buffer.get_iter_at_mark(buffer.get_insert())
        lead = "" if start.starts_line() else "\n"
        buffer.insert_at_cursor(lead + ("\n".join(paths) or text))
        self.editor.grab_focus()

    # To do

    def _draw_todo(self):
        clear(self.todo_box)
        total = 0
        for note in self.notes:
            items = [i for i in notes_text.items(note.description) if not i.done]
            if not items:
                continue
            total += len(items)
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            card.add_css_class("notes-card")
            head = Gtk.Box(spacing=8)
            name = label(title_of(note), "notes-row-title")
            name.set_hexpand(True)
            head.append(name)
            if note.next_reminder:
                head.append(label(reminder_words(note), "notes-dim"))
            head.append(
                make_button(
                    "",
                    lambda n=note.id: self.open_note(n),
                    "chevron-right",
                    tr("Open the note"),
                )
            )
            card.append(head)
            for item in items:
                check = Gtk.CheckButton()
                words = label(item.text, wrap=True)
                check.set_child(words)
                check.connect("toggled", self._on_done, note.id, item, words)
                card.append(check)
            self.todo_box.append(card)
        self.todo_about.set_label(
            tr("{total} to do", total=total)
            if total
            else tr("Nothing left. Start an item with [ ] in a note.")
        )

    def _on_done(self, check, note_id, item, words):
        # It stays in sight, struck through, until the list is drawn again.
        set_class(words, "notes-done", check.get_active())
        self.actions.set_item_done(note_id, item, check.get_active())

    # Keys

    def on_key(self, key, control):
        """True when the key was used here."""
        if key == Gdk.KEY_Escape:
            if self.leave_image():
                return True
            if self.search.get_text():
                self.search.set_text("")
                return True
            return False
        if control and key in (Gdk.KEY_n, Gdk.KEY_N):
            self.new_note()
        elif control and key in (Gdk.KEY_f, Gdk.KEY_F):
            self.search.grab_focus()
        elif control and key in (Gdk.KEY_l, Gdk.KEY_L) and (
            self.pages.get_visible_child_name() == "note"
        ):
            self.editor.toggle_list()
        elif key in (Gdk.KEY_Down, Gdk.KEY_Up) and self._searching():
            self.move(1 if key == Gdk.KEY_Down else -1)
        elif control and key in (Gdk.KEY_v, Gdk.KEY_V) and (
            self.pages.get_visible_child_name() == "note" and not self._searching()
        ):
            return self.actions.paste_image()
        else:
            return False
        return True

    def _searching(self):
        focus = self.get_root().get_focus()
        return focus is not None and focus.is_ancestor(self.search)


def image_size_ok(path):
    """Can it be shown?"""
    return os.path.isfile(path) and GdkPixbuf.Pixbuf.get_file_info(path)[0] is not None
