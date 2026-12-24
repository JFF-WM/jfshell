"""Widgets of the dock taskbar: the bar, its icon buttons and the window dots."""

import functools
import os
from typing import Any



from src.shared.i18n import tr

from ._capsule import DockCapsules
from ._model import BOX, SEPARATOR, count_text, frozen_flags, state_flags, transient_flag

# How much smaller than the app icons the launcher icon is drawn (px). The launcher
# glyph is cropped to fill its square, so it needs less room than an app icon.
LAUNCHER_ICON_INSET = 2

# Maps an alpha byte to 1 when _glyph_bounds counts it as drawn, else 0.
_ALPHA_DRAWN = bytes(1 if value > 8 else 0 for value in range(256))


def _glyph_bounds(path):
    """Box (left, top, right, bottom), as 0..1 fractions, of what an icon file draws.

    Symbolic icons keep an empty margin inside their square, so they look smaller
    than a full colour icon of the same size. Returns None when it cannot tell.
    """
    from gi.repository import GdkPixbuf

    pix = GdkPixbuf.Pixbuf.new_from_file_at_size(path, 128, 128)
    if pix is None or not pix.get_has_alpha():
        return None
    width, height = pix.get_width(), pix.get_height()
    stride, channels, data = pix.get_rowstride(), pix.get_n_channels(), pix.get_pixels()
    left, top, right, bottom = width, height, -1, -1
    for y in range(height):
        row = y * stride
        # Alpha bytes of this row as 0/1, scanned in C instead of per pixel.
        drawn = data[row + channels - 1 : row + width * channels : channels].translate(
            _ALPHA_DRAWN
        )
        first = drawn.find(1)
        if first < 0:
            continue
        left, right = min(left, first), max(right, drawn.rfind(1))
        top, bottom = min(top, y), max(bottom, y)
    if right < left or bottom < top:
        return None
    return (left / width, top / height, (right + 1) / width, (bottom + 1) / height)


def _is_multicolor_svg(path):
    """True when an SVG paints with more than one colour.

    GTK recolours every shape of a "-symbolic" icon with the text colour, which
    flattens a full colour drawing to one silhouette. Such a file can be told
    apart by the several fill colours it sets.
    """
    import re

    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            text = f.read(65536)
    except OSError:
        return False
    fills = re.findall(r"""fill\s*[=:]\s*["']?\s*([#\w(),.%]+)""", text)
    colors = {c.lower() for c in fills if c.lower() not in ("none", "currentcolor")}
    return len(colors) > 1


@functools.cache
def _crop_paintable_class():
    """The paintable that draws an icon enlarged so its glyph fills the whole square."""
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import GObject, Gdk, Graphene

    class CropPaintable(GObject.Object, Gdk.Paintable):
        def __init__(self, source, box, color):
            super().__init__()
            self.source = source
            self.box = box
            self.color = color

        def do_get_intrinsic_aspect_ratio(self):
            return 1.0

        def do_snapshot(self, snapshot, width, height):
            left, top, right, bottom = self.box
            side = min(width, height)
            full = side / max(right - left, bottom - top)
            dx = width / 2 - (left + right) / 2 * full
            dy = height / 2 - (top + bottom) / 2 * full
            snapshot.push_clip(Graphene.Rect().init(0, 0, width, height))
            snapshot.save()
            snapshot.translate(Graphene.Point().init(dx, dy))
            if self.color is not None and hasattr(self.source, "snapshot_symbolic"):
                self.source.snapshot_symbolic(snapshot, full, full, [self.color])
            else:
                self.source.snapshot(snapshot, full, full)
            snapshot.restore()
            snapshot.pop()

    return CropPaintable


class DockBar:
    """The bar of a copy of the panel on another monitor.

    The bar of the main panel window is the plugin itself; it has the same
    attributes, so the UI code treats both alike.
    """

    def __init__(self, output: str) -> None:
        self.output = output
        self.dock: Any = None
        self.widgets: dict = {}
        self.launcher_button: Any = None
        self.region: Any = None
        # The revealer of the hidden launchers (see DockTaskbarUI.create_layout).
        self.stash_group: Any = None
        self.stash_toggle: Any = None
        self.stash_revealer: Any = None
        self.stash_box: Any = None


class DockTaskbarUI:
    """Builds the bar and keeps its buttons in step with the entries."""

    # Built-in look of the badges (audio, always on top, sticky, transient output). Each one brings
    # its own background and ring, so the white glyph stays readable on light
    # icons even without dock_taskbar.css, which can restyle them.
    #
    # The state badges are 12px discs with no padding on purpose: two of them
    # side by side take 24px, which leaves the top-right corner of a 40px icon
    # (the default icon_size) to the 16px audio badge.
    #
    # The same provider carries the look of an icon being dragged, and of an
    # app whose windows jff froze: the icon (not its badges) and the thumbnail
    # of a frozen window lose their colour.
    # How long the revealer of the hidden launchers takes to open or close.
    STASH_TRANSITION_MS = 200

    # Room of the running bar under an icon in the "badge" indicator style: the
    # height of its slot, and the gap between the icon and the slot, on top of
    # the spacing of the button (px).
    RUNNING_SLOT_HEIGHT = 2
    RUNNING_GAP = 0
    # Quiet look: tall enough for the hollow mark, and closer to the icon.
    QUIET_SLOT_HEIGHT = 4
    # Quiet look: a dot per further window beside the bar, instead of the number.
    QUIET_EXTRA_DOTS = 2
    QUIET_BADGE_ICON = 9

    BADGE_CSS = """
.dock-taskbar-audio {
  padding: 2px;
  border-radius: 50%;
  color: #ffffff;
  color: var(--theme-fg-on-accent, #ffffff);
  background-color: #3584e4;
  background-color: var(--theme-status-accent, #3584e4);
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.85), 0 1px 3px rgba(0, 0, 0, 0.5);
}

.dock-taskbar-audio.muted {
  color: rgba(255, 255, 255, 0.8);
  background-color: #3a3a3a;
}

.dock-taskbar-count {
  min-width: 14px;
  min-height: 14px;
  padding: 0 3px;
  border-radius: 7px;
  font-size: 9px;
  font-weight: 700;
  color: #ffffff;
  color: var(--theme-fg-on-accent, #ffffff);
  background-color: #3584e4;
  background-color: var(--theme-status-accent, #3584e4);
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.85), 0 1px 3px rgba(0, 0, 0, 0.5);
}

.dock-taskbar-running {
  min-width: 14px;
  min-height: 2px;
  border-radius: 1px;
  background-color: rgba(255, 255, 255, 0.78);
  background-color: color-mix(in srgb, var(--main-text, #ffffff) 78%, transparent);
}

.dock-taskbar-button.focused .dock-taskbar-running {
  background-color: #3584e4;
  background-color: var(--theme-status-accent, #3584e4);
}

.dock-taskbar-button.hollow .dock-taskbar-running,
.dock-taskbar-button.hollow .dock-taskbar-dot {
  min-width: 3px;
  min-height: 3px;
  border-radius: 50%;
  background: none;
  border: 1px solid color-mix(in srgb, var(--main-text, #ffffff) 70%, transparent);
}

.dock-taskbar-state {
  padding: 0;
  border-radius: 50%;
  color: #ffffff;
  background-color: #77767b;
  background-color: var(--theme-state-badge, #77767b);
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.85), 0 1px 3px rgba(0, 0, 0, 0.5);
}

.dock-taskbar-button.dragging {
  opacity: 0.7;
}

.dock-taskbar-button.frozen .dock-taskbar-icon {
  filter: grayscale(1);
  opacity: 0.75;
}

.dock-preview-card.frozen .dock-preview-picture,
.dock-preview-card.frozen .dock-preview-placeholder,
.dock-preview-frame.frozen .dock-preview-picture,
.dock-preview-frame.frozen .dock-preview-placeholder {
  filter: grayscale(1);
}
"""

    # Compact layout: icons sit close together, as on a dock, instead of
    # carrying the wide padding GTK and the panel themes give every button.
    # GTK takes each property from the highest-priority provider that sets it,
    # whatever the selector, so this sits one step above the APPLICATION
    # priority of the themes and dock_taskbar.css, the padding comes from the
    # ``layout.button_padding`` setting instead. ``{pad}`` is filled in.
    LAYOUT_PRIORITY_OFFSET = 1
    LAYOUT_CSS = """
.dock-taskbar-button,
.dock-taskbar-stash-toggle {
  min-width: 0;
  min-height: 0;
  margin: 0;
  padding: {pad}px;
  border-radius: 10px;
}

.dock-taskbar-stash-toggle {
  padding: {pad}px 0;
}

.dock-taskbar-separator {
  margin: 6px 2px;
}
"""

    # Quiet look of the marks and the speaker. Here and not in dock_taskbar.css:
    # it has to win over BADGE_CSS, which is a provider of its own.
    QUIET_CSS = """
.quiet .dock-taskbar-running,
.quiet .dock-taskbar-window-dot {
  min-width: 4px;
  min-height: 3px;
  border-radius: 2px;
  background-color: color-mix(in srgb, var(--main-text, #ffffff) 55%, transparent);
}

.quiet .dock-taskbar-running {
  transition:
    min-width 220ms cubic-bezier(0.2, 0.8, 0.3, 1),
    background-color 220ms ease;
}

.quiet .dock-taskbar-button.focused .dock-taskbar-running {
  min-width: 16px;
  background-color: var(--theme-status-accent, #3584e4);
}

.quiet .dock-taskbar-button.hollow .dock-taskbar-running {
  min-width: 2px;
  min-height: 2px;
  border-radius: 50%;
  background: none;
  border: 1px solid color-mix(in srgb, var(--main-text, #ffffff) 70%, transparent);
}

.quiet .dock-taskbar-audio {
  padding: 2px;
  box-shadow: none;
}
"""

    def __init__(self, plugin_instance):
        """Initializes the UI handler.

        Args:
            plugin_instance: The DockTaskbarPlugin instance.
        """
        self.plugin = plugin_instance
        self.config = plugin_instance.config
        self._badge_provider = None
        self._layout_provider = None
        self.capsules = DockCapsules(self)
        # The icon drag in progress (see _on_drag_begin), or None.
        self._drag = None

    # --- layout ---

    def create_layout(self, bar=None):
        """Creates the box that holds every button (``bar.dock``).

        Args:
            bar: The bar to build (``dock``, ``widgets`` and ``launcher_button``
                are its attributes). Defaults to the plugin itself, which is the
                bar of the main panel window; the others are the copies on the
                other monitors.
        """
        from gi.repository import Gtk

        bar = bar or self.plugin
        bar.dock = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=self.config.spacing
        )
        bar.dock.add_css_class("dock-taskbar")
        bar.dock.set_halign(Gtk.Align.CENTER)
        bar.dock.set_valign(Gtk.Align.CENTER)
        self._create_stash(bar)
        self._install_badge_css()

    def _create_stash(self, bar):
        """Builds the revealer for the hidden launchers: a toggle button and the box.

        Launchers set to hidden (and not running) live in ``bar.stash_box``
        instead of ``bar.dock``. The group is only visible while it holds one.
        """
        from gi.repository import Gtk

        bar.stash_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=self.config.spacing
        )
        bar.stash_box.add_css_class("dock-taskbar-stash")
        bar.stash_box.set_margin_start(self.config.spacing)
        bar.stash_box.set_valign(Gtk.Align.CENTER)

        bar.stash_revealer = Gtk.Revealer()
        bar.stash_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        bar.stash_revealer.set_transition_duration(self.STASH_TRANSITION_MS)
        bar.stash_revealer.set_reveal_child(False)
        bar.stash_revealer.set_child(bar.stash_box)

        bar.stash_toggle = Gtk.Button.new_from_icon_name("pan-end-symbolic")
        bar.stash_toggle.add_css_class("flat")
        bar.stash_toggle.add_css_class("dock-taskbar-stash-toggle")
        bar.stash_toggle.set_valign(Gtk.Align.CENTER)
        bar.stash_toggle.connect("clicked", lambda _b: self._toggle_stash(bar))
        self.plugin.gtk_helper.add_cursor_effect(bar.stash_toggle)

        # One child of the dock, so the spacing of the dock leaves no gap when
        # the revealer is closed.
        bar.stash_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        bar.stash_group.set_valign(Gtk.Align.CENTER)
        bar.stash_group.set_visible(False)
        bar.stash_group.append(bar.stash_toggle)
        bar.stash_group.append(bar.stash_revealer)
        bar.dock.append(bar.stash_group)

    def _toggle_stash(self, bar):
        """Opens or closes the revealer of the hidden launchers."""
        self.plugin.preview.hide()
        revealer = bar.stash_revealer
        revealer.set_reveal_child(not revealer.get_reveal_child())
        self._set_stash_icon(bar)

    def close_stash(self):
        """Closes the revealer of the hidden launchers on every bar."""
        for bar in self.plugin.all_bars():
            if bar.stash_revealer.get_reveal_child():
                bar.stash_revealer.set_reveal_child(False)
                self._set_stash_icon(bar)

    @staticmethod
    def _set_stash_icon(bar):
        opened = bar.stash_revealer.get_reveal_child()
        bar.stash_toggle.set_icon_name(
            "pan-start-symbolic" if opened else "pan-end-symbolic"
        )

    def attach_launcher(self, bar=None):
        """Pins the app launcher button as the first, fixed item of the bar.

        The button gets the same layout as the app buttons (icon plus the dots
        row), so its icon lines up with the others. The main bar uses the
        launcher's own button; the copies on other monitors get a button of
        their own that opens the same popover.
        """
        from gi.repository import Gtk

        p = self.plugin
        bar = bar or p
        bar.launcher_button = None
        if "app_launcher" not in p.plugins:
            return
        if bar is p:
            button = p.plugins["app_launcher"].appmenu
            # Setting the child below clears the icon name of the button.
            p.launcher_icon = button.get_icon_name() or "start-here"
        else:
            button = Gtk.Button()
            button.add_css_class("app-launcher-menu-button")
            button.connect("clicked", lambda b: p.open_launcher(b))
            p.gtk_helper.add_cursor_effect(button)
        icon_name = p.launcher_icon
        image = self._launcher_image(icon_name)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        if self.config.indicator_style == "badge":
            # No row below the icon: the launcher is as tall as its icon.
            inner.append(image)
        else:
            dots = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
            dots.add_css_class("dock-taskbar-dots")
            dots.set_halign(Gtk.Align.CENTER)
            dots.set_valign(Gtk.Align.CENTER)
            if p.position == "bottom":
                inner.append(image)
                inner.append(dots)
            else:
                inner.append(dots)
                inner.append(image)
        button.set_child(inner)
        button.launcher_icon = icon_name  # pyright: ignore
        button.launcher_image = image  # pyright: ignore
        button.add_css_class("dock-taskbar-button")
        button.set_halign(Gtk.Align.CENTER)
        button.set_valign(Gtk.Align.CENTER)
        button.set_hexpand(False)
        button.set_vexpand(False)
        # First child: the revealer was added to the dock when the layout was built.
        bar.dock.prepend(button)
        bar.launcher_button = button

    def show_launcher_icon(self, bar, icon_name):
        """Puts another icon in the launcher button, at the size of the old one."""
        button = bar.launcher_button
        if button is None or button.launcher_icon == icon_name:
            return
        old, new = button.launcher_image, self._launcher_image(icon_name)
        inner = old.get_parent()
        inner.insert_child_after(new, old)
        inner.remove(old)
        button.launcher_icon, button.launcher_image = icon_name, new
        self._refresh_launcher(bar)

    def _launcher_image(self, icon_name):
        """The launcher icon, sized like the app icons.

        A symbolic icon is cropped to its glyph and scaled to fill the icon size,
        since its own margin would make it look smaller than the app icons.
        """
        from gi.repository import Gdk, GdkPixbuf, Gtk

        size = self.config.icon_size - LAUNCHER_ICON_INSET
        image = Gtk.Image.new_from_icon_name(icon_name)
        image.add_css_class("dock-taskbar-icon")
        image.set_pixel_size(size)
        try:
            theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
            icon = theme.lookup_icon(
                icon_name,
                None,
                128,
                1,
                Gtk.TextDirection.NONE,
                # A full colour icon keeps its own colours.
                Gtk.IconLookupFlags.FORCE_SYMBOLIC
                if icon_name.endswith("-symbolic")
                else Gtk.IconLookupFlags(0),
            )
            gfile = icon.get_file()
            path = gfile.get_path() if gfile is not None else None
            box = _glyph_bounds(path) if path else None
            if box is None:
                return image
            source, color = icon, None
            if icon_name.endswith("-symbolic"):
                if _is_multicolor_svg(path):
                    # GTK would flatten it to one colour; draw the file as it is.
                    source = Gdk.Texture.new_for_pixbuf(
                        GdkPixbuf.Pixbuf.new_from_file_at_size(path, 256, 256)
                    )
                else:
                    # Only a symbolic icon is drawn in the text color.
                    color = image.get_color()
            image.set_from_paintable(_crop_paintable_class()(source, box, color))
            image.set_size_request(size, size)
            image.set_halign(Gtk.Align.CENTER)
            image.set_valign(Gtk.Align.CENTER)
        except Exception:
            self.plugin.logger.debug("Launcher icon crop failed", exc_info=True)
        return image

    @staticmethod
    def _add_provider(display, css, priority):
        from gi.repository import Gtk

        provider = Gtk.CssProvider()
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(css)
        else:
            provider.load_from_data(css.encode())
        Gtk.StyleContext.add_provider_for_display(display, provider, priority)
        return provider

    def _install_badge_css(self):
        """Registers the built-in badge and layout styles once for the whole display."""
        from gi.repository import Gdk, Gtk

        display = Gdk.Display.get_default()
        if display is None:
            return
        if self._badge_provider is None:
            self._badge_provider = self._add_provider(
                display, self.BADGE_CSS, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        if self._layout_provider is None:
            css = self.LAYOUT_CSS.replace("{pad}", str(self.config.button_padding))
            css += DockCapsules.CSS
            if self.config.quiet:
                css += self.QUIET_CSS
            self._layout_provider = self._add_provider(
                display,
                css,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + self.LAYOUT_PRIORITY_OFFSET,
            )

    def remove_badge_css(self):
        """Unregisters the built-in badge and layout styles (plugin disabled)."""
        from gi.repository import Gdk, Gtk

        display = Gdk.Display.get_default()
        for attr in ("_badge_provider", "_layout_provider"):
            provider = getattr(self, attr)
            if display is not None and provider is not None:
                Gtk.StyleContext.remove_provider_for_display(display, provider)
            setattr(self, attr, None)

    # --- widget factories ---

    def create_button(self, entry):
        """An icon button: the icon plus a row/column of window dots on the screen edge."""
        from gi.repository import Gtk

        p = self.plugin
        button = Gtk.Button()
        button.add_css_class("dock-taskbar-button")
        button.set_halign(Gtk.Align.CENTER)
        button.set_valign(Gtk.Align.CENTER)
        button.set_hexpand(False)
        button.set_vexpand(False)
        button.entry_key = entry.key  # pyright: ignore

        button.icon = Gtk.Image()  # pyright: ignore
        button.icon.add_css_class("dock-taskbar-icon")  # pyright: ignore
        button.icon.set_pixel_size(self.config.icon_size)  # pyright: ignore
        button.dots = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)  # pyright: ignore
        button.dots.add_css_class("dock-taskbar-dots")  # pyright: ignore
        button.dots.set_halign(Gtk.Align.CENTER)  # pyright: ignore
        button.dots.set_valign(Gtk.Align.CENTER)  # pyright: ignore
        button.dot_widgets = []  # pyright: ignore

        # The dots (style "dots") sit on the side of the screen edge the panel is on.
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        # A small speaker badge sits in the corner of the icon while its app
        # plays sound (see set_audio).
        badge = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        badge.set_pixel_size(self.QUIET_BADGE_ICON if self.config.quiet else 12)
        badge.add_css_class("dock-taskbar-audio")
        badge.set_halign(Gtk.Align.END)
        badge.set_valign(Gtk.Align.START)
        badge.set_can_target(False)
        badge.set_visible(False)
        button.badge = badge  # pyright: ignore
        overlay = Gtk.Overlay()
        overlay.set_child(button.icon)  # pyright: ignore
        overlay.add_overlay(badge)

        # The always-on-top, sticky and transient-output badges share one box in the opposite
        # (top-left) corner, so they can show together with the speaker badge
        # (see set_state_badges). Like it, they never take clicks.
        state_badges = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        state_badges.set_halign(Gtk.Align.START)
        state_badges.set_valign(Gtk.Align.START)
        state_badges.set_can_target(False)
        state_badges.set_visible(False)
        button.state_badges = state_badges  # pyright: ignore
        for attr, icon_name, css in (
            ("badge_atop", "go-top-symbolic", "dock-taskbar-badge-atop"),
            ("badge_sticky", "pin-symbolic", "dock-taskbar-badge-sticky"),
            # At least one window is on an output made with ``output create``.
            (
                "badge_transient",
                "video-display-symbolic",
                "dock-taskbar-badge-transient",
            ),
            # Some, not all, windows frozen, all of them grey the icon instead.
            (
                "badge_frozen",
                "media-playback-pause-symbolic",
                "dock-taskbar-badge-frozen",
            ),
        ):
            image = Gtk.Image.new_from_icon_name(icon_name)
            image.set_pixel_size(12)
            image.add_css_class("dock-taskbar-state")
            image.add_css_class(css)
            image.set_can_target(False)
            image.set_visible(False)
            setattr(button, attr, image)
            state_badges.append(image)
        overlay.add_overlay(state_badges)

        if self.config.indicator_style == "badge":
            # A thin bar while the app runs, in a slot of its own under the icon so
            # it never touches the artwork. The slot is always there, running or
            # not: every button keeps its height, and the icons stay on one line.
            # A number sits in the bottom-right corner of the icon (the others are
            # taken by the sound and state badges) from two windows on.
            running = Gtk.Box()
            running.add_css_class("dock-taskbar-running")
            running.set_halign(Gtk.Align.CENTER)
            running.set_valign(Gtk.Align.CENTER)
            running.set_can_target(False)
            running.set_visible(False)
            slot = Gtk.Box()
            slot.add_css_class("dock-taskbar-running-slot")
            slot.set_size_request(
                -1,
                self.QUIET_SLOT_HEIGHT if self.config.quiet else self.RUNNING_SLOT_HEIGHT,
            )
            if self.config.quiet:
                inner.set_spacing(1)
            slot.set_margin_top(self.RUNNING_GAP)
            slot.set_can_target(False)
            marks = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
            marks.set_halign(Gtk.Align.CENTER)
            marks.set_hexpand(True)
            marks.append(running)
            button.window_dots = []  # pyright: ignore
            for _ in range(self.QUIET_EXTRA_DOTS if self.config.quiet else 0):
                dot = Gtk.Box()
                dot.add_css_class("dock-taskbar-window-dot")
                dot.set_valign(Gtk.Align.CENTER)
                dot.set_visible(False)
                marks.append(dot)
                button.window_dots.append(dot)  # pyright: ignore
            slot.append(marks)
            count = Gtk.Label()
            count.add_css_class("dock-taskbar-count")
            count.set_halign(Gtk.Align.END)
            count.set_valign(Gtk.Align.END)
            count.set_can_target(False)
            count.set_visible(False)
            overlay.add_overlay(count)
            button.running_bar = running  # pyright: ignore
            button.count_badge = count  # pyright: ignore
            inner.append(overlay)
            inner.append(slot)
        elif p.position == "bottom":
            inner.append(overlay)
            inner.append(button.dots)  # pyright: ignore
        else:
            inner.append(button.dots)  # pyright: ignore
            inner.append(overlay)
        button.set_child(inner)

        button.connect("clicked", self._on_clicked)
        self._add_gestures(button)
        self.add_drag(button)
        p.gtk_helper.add_cursor_effect(button)
        return button

    def create_separator(self):
        """A thin line between the pinned launchers and the other apps."""
        from gi.repository import Gtk

        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        sep.add_css_class("dock-taskbar-separator")
        return sep

    def _add_gestures(self, button):
        """Right click (menu), middle click (new window), scroll (cycle) and hover."""
        from gi.repository import Gtk

        middle = Gtk.GestureClick(button=2)
        middle.connect("pressed", self._on_middle_click)
        button.add_controller(middle)
        self.add_hover_gestures(button)

    def add_hover_gestures(self, button):
        """What an icon and a capsule share: right click, scroll and hover."""
        from gi.repository import Gtk

        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_right_click)
        button.add_controller(right)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_hover_enter)
        motion.connect("leave", self._on_hover_leave)
        button.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        button.add_controller(scroll)

    # --- gesture callbacks ---

    def _on_clicked(self, button):
        self.plugin.preview.hide()
        self.plugin.activate(button.entry_key)

    def _on_right_click(self, gesture, n_press, x, y):
        self.plugin.preview.hide()
        button = gesture.get_widget()
        self.plugin.menu.show_app(
            button, x, y, self.plugin.entry_map.get(button.entry_key)
        )

    def _on_middle_click(self, gesture, n_press, x, y):
        self.plugin.preview.hide()
        entry = self.plugin.entry_map.get(gesture.get_widget().entry_key)
        if entry is not None:
            self.plugin.launch(entry)

    def _on_scroll(self, controller, dx, dy):
        self.plugin.preview.hide()
        key = controller.get_widget().entry_key
        # dy > 0 is scroll down (next window), dy < 0 is scroll up (previous).
        return bool(self.plugin.cycle(key, 1 if dy > 0 else -1))

    def _on_hover_enter(self, controller, x, y):
        if self.dragging:
            return
        self.plugin.preview.on_enter(controller.get_widget())

    def _on_hover_leave(self, controller):
        self.plugin.preview.on_leave(controller.get_widget())

    # --- drag and drop ---
    #
    # The drag never leaves the panel, so it is done with a plain GestureDrag
    # instead of Wayland drag and drop: no data offer, no compositor support
    # needed. The button follows the pointer along the bar while the mouse is
    # held, and the new place is committed on release.

    @property
    def dragging(self):
        """Whether an icon is being dragged right now."""
        return self._drag is not None and self._drag["active"]

    def add_drag(self, button, capture=False):
        """Lets an icon be dragged to another place on its bar.

        ``capture`` is for a widget with buttons inside, which see the press first.
        """
        from gi.repository import Gtk

        gesture = Gtk.GestureDrag()  # primary button
        if capture:
            gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("drag-begin", self._on_drag_begin)
        gesture.connect("drag-update", self._on_drag_update)
        gesture.connect("drag-end", self._on_drag_end)
        gesture.connect("cancel", self._on_drag_cancel)
        button.add_controller(gesture)

    @staticmethod
    def _drag_threshold():
        from gi.repository import Gtk

        try:
            return max(1, int(Gtk.Settings.get_default().props.gtk_dnd_drag_threshold))
        except Exception:
            return 8

    def _bar_of(self, widget):
        """The bar whose dock or revealer holds ``widget``, or None."""
        parent = widget.get_parent()
        return next(
            (
                b
                for b in self.plugin.all_bars()
                if parent is b.dock or parent is b.stash_box
            ),
            None,
        )

    def _on_drag_begin(self, gesture, x, y):
        button = gesture.get_widget()
        bar = self._bar_of(button)
        if bar is None or button.entry_key not in self.plugin.entry_map:
            self._drag = None
            return
        # Nothing happens until the pointer moves past the threshold, so a
        # plain click still reaches the button.
        self._drag = {
            "button": button,
            "bar": bar,
            # The dock, or the revealer: an icon is moved inside its own.
            "container": button.get_parent(),
            "start_x": x,
            "start_y": y,
            "active": False,
        }

    def _on_drag_update(self, gesture, off_x, off_y):
        from gi.repository import Gtk

        drag = self._drag
        if drag is None or drag["button"] is not gesture.get_widget():
            return
        button, bar, container = drag["button"], drag["bar"], drag["container"]
        if not drag["active"]:
            if (
                abs(off_x) < self._drag_threshold()
                and abs(off_y) < self._drag_threshold()
            ):
                return
            # Claiming the sequence cancels the button's own click.
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            drag["active"] = True
            self.plugin.preview.hide()
            self.plugin.menu.popdown()
            button.add_css_class("dragging")
        # start + offset is the pointer in the button's current coordinates,
        # even after the button has moved.
        ok, rect = button.compute_bounds(container)
        if ok:
            self._move_to(
                bar, container, button, rect.get_x() + drag["start_x"] + off_x
            )

    @staticmethod
    def _move_to(bar, container, button, x):
        """Puts ``button`` in the gap of its box (the dock or the revealer) nearest to ``x``.

        The gap is before the first other item whose middle is right of the
        pointer (or after the last item). On the dock the launcher button stays
        first and the revealer last; an icon never leaves its own box.
        """
        in_dock = container is bar.dock
        previous = bar.launcher_button if in_dock else None
        child = container.get_first_child()
        while child is not None:
            if child is not button and not (
                in_dock and (child is bar.launcher_button or child is bar.stash_group)
            ):
                ok, rect = child.compute_bounds(container)
                if ok and x < rect.get_x() + rect.get_width() / 2:
                    break
                previous = child
            child = child.get_next_sibling()
        if button.get_prev_sibling() is not previous:
            container.reorder_child_after(button, previous)

    def _on_drag_end(self, gesture, off_x, off_y):
        drag, self._drag = self._drag, None
        if drag is None or not drag["active"]:
            return
        button = drag["button"]
        button.remove_css_class("dragging")
        if button.get_parent() is not drag["container"]:
            return
        bar = drag["bar"]
        keys = {id(w): k for k, w in bar.widgets.items()}
        nxt = button.get_next_sibling()
        prev = button.get_prev_sibling()
        if nxt is not None and id(nxt) in keys:
            target, after = keys[id(nxt)], False
        elif prev is not None and id(prev) in keys:
            target, after = keys[id(prev)], True
        else:
            return
        # Later: the move rebuilds buttons, maybe this one too.
        self.plugin.glib.idle_add(
            self.plugin.move_entry, button.entry_key, target, after
        )

    def _on_drag_cancel(self, gesture, sequence):
        drag = self._drag
        if drag is None or drag["button"] is not gesture.get_widget():
            return
        self._drag = None
        if drag["active"]:
            drag["button"].remove_css_class("dragging")
            # Put the bar back the way the entries say.
            self.plugin.glib.idle_add(self._resync)

    def _resync(self):
        self.plugin.sync()
        return False

    # --- syncing ---

    def apply(self, entries, bar=None):
        """Creates, updates, removes and orders the widgets so they mirror ``entries``.

        Args:
            entries: What the bar shows.
            bar: The bar to update (defaults to the plugin's own).
        """
        bar = bar or self.plugin
        wanted = {e.key for e in entries}
        for key in [k for k in bar.widgets if k not in wanted]:
            self._remove(key, bar)

        desired = []
        stashed = []
        for entry in entries:
            widget = bar.widgets.get(entry.key)
            if widget is None:
                if entry.kind == SEPARATOR:
                    widget = self.create_separator()
                elif entry.kind == BOX:
                    widget = self.capsules.create(entry)
                else:
                    widget = self.create_button(entry)
                bar.widgets[entry.key] = widget
            # A hidden launcher without windows lives in the revealer.
            self._place(widget, bar.stash_box if entry.stashed else bar.dock)
            if entry.kind == BOX:
                self.capsules.update(widget, entry)
            elif entry.kind != SEPARATOR:
                self.update_button(widget, entry)
            (stashed if entry.stashed else desired).append(widget)

        current = []
        child = bar.dock.get_first_child()
        while child is not None:
            if child is not bar.launcher_button and child is not bar.stash_group:
                current.append(child)
            child = child.get_next_sibling()
        # A dragged button follows the pointer, the drop decides its place.
        if not self.dragging:
            if current != desired:
                # The launcher button stays first.
                previous = bar.launcher_button
                for widget in desired:
                    bar.dock.reorder_child_after(widget, previous)
                    previous = widget
            # The revealer stays last.
            last = desired[-1] if desired else bar.launcher_button
            if bar.stash_group.get_prev_sibling() is not last:
                bar.dock.reorder_child_after(bar.stash_group, last)

        self._apply_stash(bar, stashed)
        self._refresh_launcher(bar)

    def _refresh_launcher(self, bar):
        """Keeps the launcher icon at ``layout.icon_size``, like the app icons."""
        from gi.repository import Gtk

        image = getattr(bar.launcher_button, "launcher_image", None)
        if image is None:
            return
        size = self.config.icon_size
        if image.get_storage_type() == Gtk.ImageType.PAINTABLE:
            if image.get_size_request() != (size, size):
                image.set_size_request(size, size)
        elif image.get_pixel_size() != size:
            image.set_pixel_size(size)

    def _place(self, widget, home):
        """Puts a button into ``home`` (the dock or the revealer) when it is elsewhere."""
        parent = widget.get_parent()
        if parent is home:
            return
        if parent is not None:
            # Popovers parented to the widget have to go first, or GTK complains.
            self.plugin.preview.forget(widget)
            self.plugin.menu.forget(widget)
            parent.remove(widget)
        home.append(widget)

    def _apply_stash(self, bar, stashed):
        """Orders the revealer's buttons and shows its toggle only when it has any."""
        current = []
        child = bar.stash_box.get_first_child()
        while child is not None:
            current.append(child)
            child = child.get_next_sibling()
        # A dragged icon follows the pointer, the drop decides its place.
        if current != stashed and not self.dragging:
            previous = None
            for widget in stashed:
                bar.stash_box.reorder_child_after(widget, previous)
                previous = widget
        bar.stash_group.set_visible(bool(stashed))
        bar.stash_toggle.set_tooltip_text(
            tr("Hidden apps ({count})", count=len(stashed))
        )
        if not stashed and bar.stash_revealer.get_reveal_child():
            bar.stash_revealer.set_reveal_child(False)
            self._set_stash_icon(bar)

    def clear(self, bar):
        """Removes every button of a bar (it is going away)."""
        for key in list(bar.widgets):
            self._remove(key, bar)

    def _remove(self, key, bar=None):
        p = self.plugin
        bar = bar or p
        widget = bar.widgets.pop(key, None)
        if widget is None:
            return
        # Popovers parented to the widget have to go first, or GTK complains.
        p.preview.forget(widget)
        p.menu.forget(widget)
        if self._drag is not None and self._drag["button"] is widget:
            self._drag = None
        parent = widget.get_parent()
        if parent is not None:
            parent.remove(widget)

    def update_button(self, button, entry):
        """Writes the visible state of an entry to its button, skipping no-op updates."""
        p = self.plugin
        icon = p.icon_for(entry)
        name = p.name_for(entry)
        count = len(entry.views)
        # Open, but only inside a container: one hollow mark.
        hollow = not count and bool(entry.contained)
        count = count or int(hollow)
        dots = (
            min(count, self.config.max_indicators) if self.config.show_indicators else 0
        )
        # Derived from the windows already listed for this sync: no extra IPC.
        atop, sticky = (
            state_flags(entry.views)
            if self.config.show_state_badges
            else (False, False)
        )
        transient = self.config.show_state_badges and transient_flag(entry.views)
        all_frozen, any_frozen = frozen_flags(entry.views)
        state = (
            icon,
            self.config.icon_size,
            name,
            count,
            dots,
            entry.focused,
            entry.pinned,
            atop,
            sticky,
            all_frozen,
            any_frozen,
            transient,
            hollow,
        )
        if getattr(button, "_dock_state", None) == state:
            return
        button._dock_state = state  # pyright: ignore

        button.entry_key = entry.key  # pyright: ignore
        self._set_icon(button.icon, icon, self.config.icon_size)  # pyright: ignore
        # The thumbnails replace the tooltip while they are open (see preview).
        button.set_tooltip_text(
            tr("{name} (in a container)", name=name) if hollow else name
        )
        for css, on in (
            ("running", count > 0),
            ("hollow", hollow),
            ("focused", entry.focused),
            ("grouped", count > 1),
            ("pinned", entry.pinned),
            ("frozen", all_frozen),
        ):
            if on:
                button.add_css_class(css)
            else:
                button.remove_css_class(css)
        if self.config.indicator_style == "badge":
            self._set_count_badge(
                button, count if self.config.show_indicators else 0
            )
        else:
            self._set_dots(button, dots)
        self.set_state_badges(
            button, atop, sticky, any_frozen and not all_frozen, transient
        )

    @staticmethod
    def _set_icon(image, icon, size):
        from gi.repository import Gio

        if os.path.isabs(icon) and os.path.exists(icon):
            image.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(icon)))
        else:
            image.set_from_icon_name(icon)
        image.set_pixel_size(size)

    @staticmethod
    def _set_count_badge(button, count):
        """The bar of a running app, and the number of its windows from two on."""
        button.running_bar.set_visible(count > 0)
        if button.window_dots:
            for index, dot in enumerate(button.window_dots):
                dot.set_visible(count > index + 1)
            return
        button.count_badge.set_visible(count > 1)
        if count > 1:
            button.count_badge.set_label(count_text(count))

    @staticmethod
    def _set_dots(button, count):
        from gi.repository import Gtk

        while len(button.dot_widgets) < count:
            dot = Gtk.Box()
            dot.add_css_class("dock-taskbar-dot")
            button.dots.append(dot)
            button.dot_widgets.append(dot)
        while len(button.dot_widgets) > count:
            button.dots.remove(button.dot_widgets.pop())

    @staticmethod
    def set_audio(button, playing, muted):
        """Shows the speaker badge: sound is playing, or playing but muted."""
        state = (playing, muted)
        if getattr(button, "_audio_state", None) == state:
            return
        button._audio_state = state  # pyright: ignore
        badge = button.badge
        badge.set_visible(playing or muted)
        badge.set_from_icon_name(
            "audio-volume-muted-symbolic" if muted else "audio-volume-high-symbolic"
        )
        if muted:
            badge.add_css_class("muted")
        else:
            badge.remove_css_class("muted")

    @staticmethod
    def set_state_badges(
        button: Any,
        atop: bool,
        sticky: bool,
        frozen: bool = False,
        transient: bool = False,
    ) -> None:
        """Shows the always-on-top, sticky, frozen and transient-output badges.

        No-op updates are skipped.
        """
        state = (bool(atop), bool(sticky), bool(frozen), bool(transient))
        if getattr(button, "_state_badges", None) == state:
            return
        button._state_badges = state  # pyright: ignore
        button.badge_atop.set_visible(atop)
        button.badge_sticky.set_visible(sticky)
        button.badge_frozen.set_visible(frozen)
        button.badge_transient.set_visible(transient)
        button.state_badges.set_visible(atop or sticky or frozen or transient)
