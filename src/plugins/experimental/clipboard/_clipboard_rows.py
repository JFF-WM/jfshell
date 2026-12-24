"""The list on the left of the clipboard window."""

from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from . import _clipboard_helpers as clips
from ._clipboard_format import format_age

ICONS = {
    clips.LINK: "link",
    clips.IMAGE: "photo",
    clips.FILES: "file",
    clips.CODE: "code",
    clips.TEXT: "file-text",
}
QUICK_KEYS = 9


def tabler(name, size=18):
    image = Gtk.Image.new_from_icon_name(f"tabler-{name}-symbolic")
    image.set_pixel_size(size)
    return image


def swatch(rgb, size):
    """A square of the color: one stretched pixel."""
    pixel = Gdk.MemoryTexture.new(
        1, 1, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(bytes(rgb)), 3
    )
    picture = Gtk.Picture(
        paintable=pixel, can_shrink=True, content_fit=Gtk.ContentFit.FILL
    )
    picture.set_size_request(size, size)
    return picture


def load_picture(path, picture):
    """Reads the file without blocking."""

    def on_read(file, result):
        try:
            _, data, _ = file.load_contents_finish(result)
            picture.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)))
        except GLib.Error:
            pass

    Gio.File.new_for_path(path).load_contents_async(None, on_read)


class Row(Gtk.ListBoxRow):
    """One entry: a picture of it, two lines, and the key that pastes it."""

    def __init__(self, clip, app_name, size, title_length):
        super().__init__()
        self.clip = clip
        self.app_name = app_name
        self.key = None
        self.add_css_class("clipboard-dialog-row")

        box = Gtk.Box(spacing=11)
        box.append(self._lead(size))

        words = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        title = Gtk.Label(
            label=clips.title_of(clip, title_length),
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
        )
        title.add_css_class("clipboard-dialog-row-title")
        if clip.kind == clips.CODE and not clip.label:
            title.add_css_class("monospace")
        self.about = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.about.add_css_class("clipboard-dialog-row-subtitle")
        words.append(title)
        words.append(self.about)
        box.append(words)

        # The number that pastes it, or its place among the marked ones
        self.badge = Gtk.Label(valign=Gtk.Align.CENTER)
        self.badge.add_css_class("clipboard-dialog-key")
        box.append(self.badge)
        self.set_child(box)
        self.tick()

    def _lead(self, size):
        clip = self.clip
        lead = Gtk.Box(halign=Gtk.Align.START, valign=Gtk.Align.CENTER)
        lead.set_size_request(size, size)
        lead.set_overflow(Gtk.Overflow.HIDDEN)
        lead.add_css_class("clipboard-dialog-lead")
        rgb = clips.parse_color(clip.content) if clip.kind == clips.COLOR else None
        if clip.image:
            picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.COVER)
            picture.set_size_request(size, size)
            load_picture(clip.thumbnail or clip.image, picture)
            # A large picture must not make the row grow.
            frame = Gtk.ScrolledWindow(
                hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                vscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                child=picture,
                can_target=False,
            )
            frame.set_size_request(size, size)
            lead.append(frame)
        elif rgb:
            lead.append(swatch(rgb, size))
        else:
            icon = tabler("lock" if clip.secret else ICONS[clip.kind], 20)
            icon.set_hexpand(True)
            icon.add_css_class("clipboard-dialog-icon-text")
            lead.append(icon)
            # Or the icon's wish for room would become the row's.
            lead.set_hexpand(False)
        return lead

    def tick(self):
        """Words that change by themselves."""
        clip = self.clip
        if clip.expires is not None:
            left = max(0, round(clip.expires - GLib.get_real_time() / 1e6))
            self.about.set_label(tr("Forgotten in {left} s", left=left))
            return
        parts = (self.app_name, format_age(clip.time))
        self.about.set_label(" · ".join(part for part in parts if part))

    def set_badge(self, text, marked=False):
        self.badge.set_label(text or "")
        self.badge.set_visible(bool(text))
        for widget in (self.badge, self):
            (widget.add_css_class if marked else widget.remove_css_class)("marked")
