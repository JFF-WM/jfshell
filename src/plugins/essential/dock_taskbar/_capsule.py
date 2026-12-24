"""Capsules of the dock taskbar: the windows of a jff container, shown together.

A capsule takes one of three shapes. Folded, while its container is not in use:
a stack of icons and the number of windows. Unfolded with a few windows: an icon
at full size for each, in the order of the tabs. Unfolded with more: the window in
front at full size, and every window as a small icon in two rows, so the capsule
does not grow with the container and a window is always in the same place.

Tabbed and tiled containers look alike. In a tabbed one the icons of the tabs that
are not shown are dimmed, in a tiled one every window is on screen and none is.
"""


from src.shared.i18n import tr

from ._model import BOX_FULL_TABS, any_audio, box_is_tiled, count_text, grid_cells

# Icons of the folded stack, and how much of each one the next covers.
STACK_ICONS = 3
STACK_OVERLAP = 0.36


class DockCapsules:
    """Builds the capsules and keeps them in step with their entries."""

    # Room around the icons inside a capsule (px): the ring of the window in front
    # is drawn in it.
    INSET = 4
    GRID_GAP = 3

    CSS = """
.dock-capsule {
  padding: 0 6px;
  border-radius: 13px;
  border: 1px solid transparent;
  background-color: color-mix(in srgb, var(--main-text, #ffffff) 9%, transparent);
  transition: background-color 180ms ease, border-color 180ms ease;
}

.dock-capsule.folded:hover {
  background-color: color-mix(in srgb, var(--main-text, #ffffff) 15%, transparent);
}

.dock-capsule.opened {
  border-color: color-mix(in srgb, var(--theme-status-accent, #3584e4) 50%, transparent);
  background-color: color-mix(in srgb, var(--theme-status-accent, #3584e4) 17%, transparent);
}

.dock-capsule.dragging {
  opacity: 0.7;
}

.dock-capsule-button,
.dock-capsule-tab,
.dock-capsule-mini {
  min-width: 0;
  min-height: 0;
  padding: 0;
  margin: 0;
  border: none;
  background: none;
  box-shadow: none;
  outline-offset: 1px;
}

.dock-capsule-tab {
  border-radius: 10px;
}

.dock-capsule-mini {
  border-radius: 5px;
}

.dock-capsule-tab .dock-capsule-icon,
.dock-capsule-mini .dock-capsule-icon {
  transition: opacity 150ms ease, transform 180ms cubic-bezier(0.2, 0.8, 0.3, 1);
}

.dock-capsule.tabbed .dock-capsule-tab:not(.front) .dock-capsule-icon {
  opacity: 0.65;
}

.dock-capsule.tabbed .dock-capsule-mini:not(.front) .dock-capsule-icon {
  opacity: 0.82;
}

.dock-capsule-button .dock-capsule-icon {
  filter: drop-shadow(0 0 2px rgba(0, 0, 0, 0.75));
}

.dock-capsule .dock-capsule-tab:hover .dock-capsule-icon,
.dock-capsule .dock-capsule-mini:hover .dock-capsule-icon {
  opacity: 1;
  transform: scale(1.08);
}

.dock-capsule.focused .dock-capsule-tab.front {
  box-shadow: 0 0 0 2px var(--theme-status-accent, #3584e4);
}

.dock-capsule.focused .dock-capsule-mini.front {
  box-shadow: 0 0 0 1px var(--theme-status-accent, #3584e4);
}

.dock-capsule .frozen .dock-capsule-icon {
  filter: grayscale(1);
}

.dock-capsule-name {
  font-size: 12px;
  font-weight: 600;
  margin: 0 3px 0 2px;
}

.dock-capsule-count {
  font-size: 12px;
  font-weight: 700;
  margin: 0 2px 0 4px;
}

.dock-capsule-rest {
  font-size: 9px;
  font-weight: 700;
}

.dock-capsule-urgent {
  min-width: 7px;
  min-height: 7px;
  border-radius: 50%;
  background-color: #ff6b35;
}

.dock-capsule-sound {
  min-width: 6px;
  min-height: 6px;
  border-radius: 50%;
  background-color: #26a269;
}

.dock-capsule-sound.muted {
  background-color: #77767b;
}
"""

    def __init__(self, ui):
        """Initializes the handler.

        Args:
            ui: The DockTaskbarUI, whose gestures and icon drawing are shared.
        """
        self.ui = ui
        self.plugin = ui.plugin

    # --- sizes ---

    @property
    def height(self):
        """Height of a capsule: that of an icon button, so the bar never grows."""
        cfg = self.plugin.config
        return cfg.icon_size + 2 * cfg.button_padding

    @property
    def tab_size(self):
        return max(12, self.height - 2 * self.INSET - 2)

    @property
    def mini_size(self):
        return max(8, (self.tab_size - self.GRID_GAP) // 2)

    @property
    def stack_size(self):
        return max(10, round(self.tab_size * 0.78))

    # --- building ---

    def create(self, entry):
        """An empty capsule, ``update`` fills it."""
        from gi.repository import Gtk

        capsule = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        capsule.add_css_class("dock-capsule")
        capsule.set_valign(Gtk.Align.CENTER)
        capsule.entry_key = entry.key  # pyright: ignore
        capsule.sound_marks = []  # pyright: ignore
        self.ui.add_hover_gestures(capsule)
        self.ui.add_drag(capsule, capture=True)
        return capsule

    def update(self, capsule, entry):
        """Rebuilds a capsule when what it shows changed."""
        icons = [self.plugin.icon_for(tab) for tab in entry.tabs]
        tiled = box_is_tiled(entry.views)
        state = (
            self.height,
            entry.name,
            entry.opened,
            entry.focused,
            entry.front,
            tiled,
            tuple(
                (v.get("id"), icon, bool(v.get("urgent")), bool(v.get("frozen")))
                for v, icon in zip(entry.views, icons)
            ),
        )
        if getattr(capsule, "_dock_state", None) == state:
            return
        capsule._dock_state = state  # pyright: ignore

        child = capsule.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            # The popovers of the preview and the menu are children too.
            if hasattr(child, "capsule_part"):
                capsule.remove(child)
            child = following
        capsule.sound_marks = []
        capsule.set_size_request(-1, self.height)
        count = len(entry.views)
        capsule.set_tooltip_text(
            tr(
                "{name_for} ({count} windows)",
                name_for=self.plugin.name_for(entry),
                count=count,
            )
        )
        for css, on in (
            ("opened", entry.opened),
            ("folded", not entry.opened),
            ("focused", entry.focused),
            ("tabbed", not tiled),
        ):
            if on:
                capsule.add_css_class(css)
            else:
                capsule.remove_css_class(css)

        if not entry.opened:
            parts = [self._stack(capsule, entry, icons)]
        elif count <= BOX_FULL_TABS:
            parts = [self._name(entry)] if entry.name else []
            parts += [
                self._tab(capsule, entry, i, icons[i], self.tab_size)
                for i in range(count)
            ]
        else:
            front = entry.views.index(entry.front_view)
            parts = [
                self._tab(capsule, entry, front, icons[front], self.tab_size),
                self._grid(capsule, entry, icons),
            ]
        previous = None
        for part in parts:
            part.capsule_part = True
            capsule.insert_child_after(part, previous)
            previous = part

    @staticmethod
    def _name(entry):
        from gi.repository import Gtk, Pango

        label = Gtk.Label(label=entry.name)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(12)
        label.add_css_class("dock-capsule-name")
        return label

    def _icon(self, icon, size):
        from gi.repository import Gtk

        image = Gtk.Image()
        image.add_css_class("dock-capsule-icon")
        self.ui._set_icon(image, icon, size)
        return image

    @staticmethod
    def _label_for_readers(widget, text):
        from gi.repository import Gtk

        widget.update_property([Gtk.AccessibleProperty.LABEL], [text])

    def _tab(self, capsule, entry, index, icon, size, mini=False):
        """The icon of one window: a click focuses it."""
        from gi.repository import Gtk

        tab, view = entry.tabs[index], entry.views[index]
        button = Gtk.Button()
        button.add_css_class("dock-capsule-mini" if mini else "dock-capsule-tab")
        button.set_valign(Gtk.Align.CENTER)
        button.set_halign(Gtk.Align.CENTER)
        if view.get("id") == entry.front:
            button.add_css_class("front")
        if view.get("frozen"):
            button.add_css_class("frozen")
        overlay = Gtk.Overlay()
        overlay.set_child(self._icon(icon, size))
        self._marks(capsule, overlay, [view])
        button.set_child(overlay)
        self._label_for_readers(button, view.get("title") or self.plugin.name_for(tab))
        button.connect("clicked", self._on_tab_clicked, view)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_tab_right_click, capsule, view.get("id"))
        button.add_controller(right)
        self.plugin.gtk_helper.add_cursor_effect(button)
        return button

    def _grid(self, capsule, entry, icons):
        """Every window as a small icon, in two rows."""
        from gi.repository import Gtk

        grid = Gtk.Grid(row_spacing=self.GRID_GAP, column_spacing=self.GRID_GAP)
        grid.set_valign(Gtk.Align.CENTER)
        shown, rest, columns = grid_cells(len(entry.views))
        for i in range(shown):
            cell = self._tab(capsule, entry, i, icons[i], self.mini_size, mini=True)
            grid.attach(cell, i % columns, i // columns, 1, 1)
        if rest:
            more = Gtk.Label(label=f"+{rest}")
            more.add_css_class("dock-capsule-rest")
            more.set_size_request(self.mini_size, self.mini_size)
            grid.attach(more, shown % columns, shown // columns, 1, 1)
        return grid

    def _stack(self, capsule, entry, icons):
        """The folded capsule: the window in front over a few others, and the count."""
        from gi.repository import Gtk

        size = self.stack_size
        step = round(size * (1 - STACK_OVERLAP))
        front = entry.views.index(entry.front_view)
        # Different apps first: three terminals say less than what else is in there.
        others = [i for i in range(len(icons)) if i != front]
        others.sort(key=lambda i: icons.index(icons[i]) != i or icons[i] == icons[front])
        chosen = [front, *others[: STACK_ICONS - 1]]
        fixed = Gtk.Fixed()
        for place, index in reversed(list(enumerate(chosen))):
            fixed.put(self._icon(icons[index], size), place * step, 0)
        fixed.set_size_request(size + step * (len(chosen) - 1), size)
        fixed.set_valign(Gtk.Align.CENTER)

        overlay = Gtk.Overlay()
        overlay.set_child(fixed)
        overlay.set_valign(Gtk.Align.CENTER)
        self._marks(capsule, overlay, entry.views)
        count = Gtk.Label(label=count_text(len(icons), 99))
        count.add_css_class("dock-capsule-count")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.append(overlay)
        row.append(count)
        button = Gtk.Button()
        button.add_css_class("dock-capsule-button")
        button.set_child(row)
        self._label_for_readers(
            button,
            tr(
                "{name_for}, {count} windows",
                name_for=self.plugin.name_for(entry),
                count=len(icons),
            ),
        )
        button.connect("clicked", self._on_stack_clicked, entry.key)
        self.plugin.gtk_helper.add_cursor_effect(button)
        return button

    def _marks(self, capsule, overlay, views):
        """The dots of an icon: a window asks for attention, or plays sound."""
        from gi.repository import Gtk

        if any(v.get("urgent") for v in views):
            overlay.add_overlay(self._dot("dock-capsule-urgent", Gtk.Align.START))
        sound = self._dot("dock-capsule-sound", Gtk.Align.END)
        sound.set_visible(False)
        overlay.add_overlay(sound)
        capsule.sound_marks.append((sound, views))

    @staticmethod
    def _dot(css, side):
        from gi.repository import Gtk

        dot = Gtk.Box()
        dot.add_css_class(css)
        dot.set_halign(side)
        dot.set_valign(Gtk.Align.START)
        dot.set_can_target(False)
        return dot

    def set_audio(self, capsule, flags):
        """Shows the sound dots. ``flags`` is (playing, muted) by window id."""
        for dot, views in capsule.sound_marks:
            playing, muted = any_audio(views, flags)
            dot.set_visible(playing or muted)
            if muted:
                dot.add_css_class("muted")
            else:
                dot.remove_css_class("muted")

    # --- callbacks ---

    def _on_tab_clicked(self, _button, view):
        self.plugin.preview.hide()
        self.plugin.focus_view(view)

    def _on_stack_clicked(self, _button, key):
        self.plugin.preview.hide()
        self.plugin.activate(key)

    def _on_tab_right_click(self, gesture, _n_press, x, y, capsule, view_id):
        from gi.repository import Gtk

        # Else the capsule opens its own menu over this one.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.plugin.preview.hide()
        entry = self.plugin.entry_map.get(capsule.entry_key)
        point = gesture.get_widget().translate_coordinates(capsule, x, y) or (0, 0)
        # The icons are rebuilt when the container changes, the capsule stays.
        self.plugin.menu.show_box(capsule, *point, entry, view_id)
