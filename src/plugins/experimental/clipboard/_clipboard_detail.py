"""The right side of the clipboard window: the entry, and what to do with it."""

import os

from gi.repository import Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from . import _clipboard_helpers as clips
from ._clipboard_format import format_age, format_size
from ._clipboard_rows import swatch, tabler


def make_button(text, on_click, icon=None, tooltip=None, css="clipboard-dialog-action"):
    """A button with words, an icon or both."""
    button = Gtk.Button(focus_on_click=False, valign=Gtk.Align.CENTER)
    button.add_css_class(css)
    if icon and text:
        box = Gtk.Box(spacing=7, halign=Gtk.Align.CENTER)
        box.append(tabler(icon, 16))
        box.append(Gtk.Label(label=text))
        button.set_child(box)
    elif icon:
        button.set_child(tabler(icon, 18))
    else:
        button.set_label(text)
    if tooltip:
        button.set_tooltip_text(tooltip)
        button.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
    button.connect("clicked", lambda _: on_click())
    return button


class Detail(Gtk.Box):
    """Shows one entry or several marked ones.

    ``actions`` is the plugin. What the user or a button changes in the text is
    what gets pasted; the entry itself stays as it was copied.
    """

    def __init__(self, actions, max_chars):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=11)
        self.add_css_class("clipboard-dialog-detail")
        self.set_hexpand(True)
        self.actions = actions
        self.max_chars = max_chars
        self.clip = None
        self.marked = []
        self.revealed = False
        self._loading = False
        # The text differs from the entry
        self.changed = False

        self.append(self._build_header())
        self.append(self._build_preview())
        self.tools = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            max_children_per_line=6,
            column_spacing=6,
            row_spacing=6,
        )
        self.append(self.tools)

        bottom = Gtk.Box(spacing=8)
        self.main_button = Gtk.Button(hexpand=True, focus_on_click=False)
        self.main_button.add_css_class("clipboard-dialog-go")
        row = Gtk.Box(spacing=9, halign=Gtk.Align.CENTER)
        row.append(tabler("clipboard", 17))
        self.main_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        row.append(self.main_label)
        key = Gtk.Label(label=tr("Enter"), valign=Gtk.Align.CENTER)
        key.add_css_class("clipboard-dialog-key")
        row.append(key)
        self.main_button.set_child(row)
        self.main_button.connect("clicked", lambda _: actions.paste_shown())
        bottom.append(self.main_button)
        self.copy_button = make_button(
            "",
            actions.copy_shown,
            "copy",
            tr("Copy only (Shift+Enter)"),
            "clipboard-dialog-button",
        )
        bottom.append(self.copy_button)
        self.bottom = bottom
        self.append(bottom)
        self.set_clip(None)

    def _build_header(self):
        header = Gtk.Box(spacing=8)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class("clipboard-dialog-title")
        self.about = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.about.add_css_class("clipboard-dialog-subtitle")
        words.append(self.title)
        words.append(self.about)
        header.append(words)
        self.pin_button = make_button(
            "", self.actions.toggle_pin, "pin", tr("Pin"), "clipboard-dialog-button"
        )
        self.delete_button = make_button(
            "",
            self.actions.delete_shown,
            "trash",
            tr("Delete"),
            "clipboard-dialog-button",
        )
        self.note_button = make_button(
            "",
            lambda: self.actions.save_as_note(self.clip),
            "note",
            tr("Save as note"),
            "clipboard-dialog-button",
        )
        header.append(self.note_button)
        header.append(self.pin_button)
        header.append(self.delete_button)
        return header

    def _build_preview(self):
        self.preview = Gtk.Stack(vexpand=True)
        self.preview.add_css_class("clipboard-dialog-preview")
        self.preview.set_overflow(Gtk.Overflow.HIDDEN)

        self.text = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=13,
            bottom_margin=13,
            left_margin=13,
            right_margin=13,
        )
        self.text.add_css_class("clipboard-dialog-text")
        self.text.get_buffer().connect("changed", self._on_changed)
        self.scroller = Gtk.ScrolledWindow(child=self.text)
        self.preview.add_named(self.scroller, "text")

        self.picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.words = Gtk.Label(
            xalign=0,
            wrap=True,
            lines=3,
            ellipsize=Pango.EllipsizeMode.END,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
        )
        self.words.add_css_class("clipboard-dialog-words")
        image = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.picture.set_vexpand(True)
        image.append(self.picture)
        image.append(self.words)
        self.preview.add_named(image, "image")

        self.color = Gtk.Box()
        self.preview.add_named(self.color, "color")

        self.empty = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.empty.add_css_class("clipboard-dialog-subtitle")
        self.preview.add_named(self.empty, "empty")
        return self.preview

    # What is shown

    def _on_changed(self, _buffer):
        if not self._loading:
            self.changed = True

    def _set_text(self, text, editable=False, code=False):
        self._loading = True
        self.text.get_buffer().set_text(text)
        self._loading = False
        self.changed = False
        self.text.set_editable(editable)
        self.text.set_cursor_visible(editable)
        self.text.set_monospace(code)
        self.scroller.get_vadjustment().set_value(0)
        self.preview.set_visible_child_name("text")

    def current_text(self):
        """The text as it was changed here, None when it is as it was copied."""
        if not self.changed:
            return None
        buffer = self.text.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    @property
    def editing(self):
        return self.text.get_editable()

    def change(self, text):
        """Puts another text in the place of the entry's, to be pasted."""
        self._set_text(text, self.editing, self.text.get_monospace())
        self.changed = True

    def edit(self):
        text = self.current_text()
        kept = self.changed
        self._set_text(
            self.clip.content if text is None else text,
            editable=True,
            code=self.clip.kind == clips.CODE,
        )
        self.changed = kept
        self.text.grab_focus()

    def set_clip(self, clip, marked=()):
        """``marked``: several entries, in the order they were marked."""
        if clip is not self.clip:
            self.revealed = False
        self.clip = clip
        self.marked = list(marked)
        self.tools.remove_all()
        shown = clip is not None or bool(marked)
        self.bottom.set_visible(shown)
        self.pin_button.set_visible(shown)
        self.note_button.set_visible(
            clip is not None
            and not marked
            and not clip.secret
            and self.actions.can_note()
        )
        self.delete_button.set_visible(shown)
        self.tools.set_visible(False)
        if marked:
            self._show_marked()
        elif clip is None:
            self.title.set_label("")
            self.about.set_label("")
            self.empty.set_label(self.actions.empty_text())
            self.preview.set_visible_child_name("empty")
        else:
            self._show_clip(clip)

    def _tool(self, text, on_click, icon=None, tooltip=None):
        button = make_button(text, on_click, icon, tooltip)
        self.tools.append(button)
        self.tools.set_visible(True)
        return button

    def _set_pinned(self, pinned):
        self.pin_button.set_tooltip_text(tr("Unpin") if pinned else tr("Pin"))
        (self.pin_button.add_css_class if pinned else self.pin_button.remove_css_class)(
            "on"
        )

    def _show_marked(self):
        self.changed = False
        self.title.set_label(tr("{count} marked", count=len(self.marked)))
        self.about.set_label(tr("In the order you marked them"))
        self._set_pinned(all(clip.pinned for clip in self.marked))
        self._set_text(clips.joined(self.marked, shown=True))
        self.main_label.set_label(self.actions.paste_words("joined"))
        self.main_button.set_sensitive(bool(clips.joined(self.marked)))
        if self.actions.can_paste_each():
            self._tool(
                tr("One after another"),
                lambda: self.actions.paste_each(False),
                "list-numbers",
                tr("Paste each one by itself, pictures too"),
            )
            self._tool(
                tr("With Tab between"),
                lambda: self.actions.paste_each(True),
                "chevron-right",
                tr("Fill the fields of a form"),
            )

    def _show_clip(self, clip):
        self.main_button.set_sensitive(True)
        self.main_label.set_label(self.actions.paste_words())
        self._set_pinned(clip.pinned)
        self.pin_button.set_visible(clip.expires is None)
        self.title.set_label(
            clip.label or (clip.secret_name if clip.secret else clips.KIND_NAMES[clip.kind])
        )
        self.about.set_label(self._about(clip))
        if clip.secret or clip.hidden_parts and not self.revealed:
            self._show_secret(clip)
        elif clip.image:
            self._show_image(clip)
        elif clip.kind == clips.COLOR:
            self._show_color(clip)
        elif clip.kind == clips.FILES:
            self._show_files(clip)
        else:
            self._show_text(clip)

    def _about(self, clip):
        if clip.kind in (clips.IMAGE, clips.FILES):
            try:
                size = sum(os.path.getsize(p) for p in clip.paths if os.path.isfile(p))
            except OSError:
                size = 0
        else:
            size = len(clip.content.encode("utf-8", "replace"))
        if clip.secret:
            size = 0
        parts = (
            self.actions.app_name(clip.app),
            format_age(clip.time),
            format_size(size) if size else "",
        )
        return " · ".join(part for part in parts if part)

    def _show_secret(self, clip):
        self._set_text(clip.content if self.revealed else self._short(clip.shown))
        self._reveal_button()
        self._tool(
            tr("Not a password") if clip.secret else tr("Nothing secret"),
            lambda: self.actions.keep(clip),
            "check",
            tr("Show it like any other text from now on"),
        )

    def _reveal_button(self):
        self._tool(
            tr("Hide") if self.revealed else tr("Show"),
            self._reveal,
            "eye-off" if self.revealed else "eye",
        )

    def _reveal(self):
        self.revealed = not self.revealed
        self.set_clip(self.clip)

    def _show_image(self, clip):
        self.changed = False
        self.picture.set_filename(clip.image)
        self.words.set_visible(bool(clip.words))
        self.words.set_label(clips.one_line(clip.words))
        self.preview.set_visible_child_name("image")
        if clip.words:
            self._tool(
                tr("Copy the words"),
                lambda: self.actions.copy_text(clip.words),
                "text-scan-2",
                tr("The text found in the picture"),
            )
        self._tool(tr("Open"), lambda: self.actions.open(clip), "external-link")

    def _show_files(self, clip):
        self._set_text("\n".join(clip.paths))
        self._tool(tr("Open"), lambda: self.actions.open(clip), "external-link")
        self._tool(
            tr("Show in folder"), lambda: self.actions.open_folder(clip), "folder"
        )

    def _show_color(self, clip):
        self.changed = False
        rgb = clips.parse_color(clip.content)
        while child := self.color.get_first_child():
            self.color.remove(child)
        sample = swatch(rgb, 40)
        sample.set_hexpand(True)
        sample.set_vexpand(True)
        self.color.append(sample)
        self.preview.set_visible_child_name("color")
        for form in clips.color_forms(rgb):
            self._tool(form, lambda f=form: self.actions.copy_text(f), None, tr("Copy"))

    def _short(self, text):
        return text[: self.max_chars] + "…" if len(text) > self.max_chars else text

    def _show_text(self, clip):
        self._set_text(self._short(clip.content), code=clip.kind == clips.CODE)
        if clip.hidden_parts:
            self._reveal_button()
        if clip.kind == clips.LINK:
            self._tool(tr("Open"), lambda: self.actions.open(clip), "external-link")
            clean = clips.without_tracking(clip.content)
            if clean != clip.content.strip():
                self._tool(
                    tr("Without tracking"),
                    lambda: self.change(clean),
                    "eraser",
                    tr("Drop what only follows you around"),
                )
        self._tool(tr("Edit"), self.edit, "pencil", tr("Change it before pasting"))
        neat = clips.pretty_json(clip.content)
        if neat and neat != clip.content:
            self._tool(
                tr("Tidy up"), lambda: self.change(neat), "code", tr("Indent the JSON")
            )
        elif "\n" in clip.content.strip():
            self._tool(
                tr("One line"),
                lambda: self.change(clips.one_line(clip.content)),
                "arrow-merge",
                tr("Join the lines"),
            )
