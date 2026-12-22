def get_plugin_metadata(panel_instance):
    from src.core.panel_mode import is_single_mode

    return {
        "id": "org.jfshell.plugin.single_panel",
        "name": "Single Panel",
        "version": "1.0.0",
        "enabled": is_single_mode(panel_instance),
        "priority": 10,
        "container": "single-panel",
        "deps": ["event_manager", "css_generator"],
        "description": "One exclusive bottom panel that hosts every widget when single panel mode is active.",
    }


def get_plugin_class():
    from gi.repository import Graphene

    from src.core.panel_mode import popover_placement
    from src.plugins.core._base import BasePlugin

    # What a popover adds around its content, both sides together (px).
    POPOVER_PADDING = 20
    SELF_SIZED = ("dock-taskbar", "live-spot")

    class SinglePanelPlugin(BasePlugin):
        """
        Layout (left to right):
            start | center (the dock) | end | systray | buttons | clock | show desktop
        It is a CenterBox: the center is centered on the panel itself, not on
        the room left between the sides, so the dock does not move when the
        menu or the tray get wider or narrower. The last five boxes share the
        right side.
        Every box name used by the classic panels is aliased to one of these
        boxes, so plugins keep their usual container strings.
        The dock sizes itself; the tray and buttons get smaller, capped icons.
        """

        def on_start(self):
            self._build()
            self._alias_classic_names()
            self.plugins["css_generator"].install_css("single-panel.css")
            self._start_size_normalizer()
            self._force_popovers_up()

        def _force_popovers_up(self):
            """The panel sits on the bottom edge, so every popover must open upward."""
            Popover = self.gtk.Popover
            if getattr(Popover, "_jf_orig_popup", None):
                return
            orig = Popover.popup
            up = self.gtk.PositionType.TOP

            def popup_up(popover):
                popover.set_position(up)
                self._place_popover(popover)
                return orig(popover)

            Popover._jf_orig_popup = orig
            Popover.popup = popup_up

        def _place_popover(self, popover):
            """Keeps a popover of the panel above it and off the sides of the screen.

            Those opened from another window, or from a popover, are left alone.
            """
            parent = popover.get_parent()
            window = parent.get_native() if parent is not None else None
            if window is None or not window.has_css_class("single-panel"):
                return
            found, bounds = parent.compute_bounds(window)
            if not found:
                return
            x, y, width = bounds.get_x(), bounds.get_y(), bounds.get_width()
            pointing, spot = popover.get_pointing_to()
            if pointing:
                # The spot counts from the content of the parent, not from its border.
                inside, origin = parent.compute_point(window, Graphene.Point())
                if inside:
                    x, y = origin.x, origin.y
                x, y, width = x + spot.x, y + spot.y, spot.width
            # A popover that is not open measures 0, its content does not.
            child = popover.get_child()
            natural = POPOVER_PADDING
            if child is not None:
                natural += child.measure(self.gtk.Orientation.HORIZONTAL, -1)[1]
            side, offset_x, offset_y = popover_placement(
                (x, y, width), natural, window.get_width()
            )
            align = {
                "start": self.gtk.Align.START,
                "center": self.gtk.Align.FILL,
                "end": self.gtk.Align.END,
            }[side]
            if popover.get_halign() != align:
                popover.set_halign(align)
            if popover.get_offset() != (offset_x, offset_y):
                popover.set_offset(offset_x, offset_y)

        def _restore_popover_popup(self):
            Popover = self.gtk.Popover
            orig = getattr(Popover, "_jf_orig_popup", None)
            if orig:
                Popover.popup = orig
                Popover._jf_orig_popup = None

        def on_disable(self):
            self._restore_popover_popup()
            if getattr(self, "_norm_timer", None):
                self.glib.source_remove(self._norm_timer)
                self._norm_timer = None

        def _start_size_normalizer(self):
            """Keeps every icon and button of the panel at the taskbar's size."""
            from src.core.panel_mode import (
                is_quiet_style,
                single_panel_metrics,
                single_tray_metrics,
            )

            self._metrics = single_panel_metrics(self._config_handler)
            self._tray_metrics = single_tray_metrics(
                self._metrics, is_quiet_style(self._config_handler)
            )
            self._norm_timer = self.glib.timeout_add(1000, self._normalize_sizes)

        def _normalize_sizes(self):
            o = self.obj
            for box in (o.single_panel_box_start, o.single_panel_box_end):
                self._normalize_widget(box, False, self._metrics)
            for box in (
                o.single_panel_box_systray,
                o.single_panel_box_buttons,
                o.single_panel_box_clock,
            ):
                self._normalize_widget(box, False, self._tray_metrics)
            return True

        def _has_label(self, widget):
            child = widget.get_first_child()
            while child is not None:
                if isinstance(child, self.gtk.Popover):
                    child = child.get_next_sibling()
                    continue
                if isinstance(child, self.gtk.Label) or self._has_label(child):
                    return True
                child = child.get_next_sibling()
            return False

        def _size_image(self, image, size):
            """Sizes named icons by pixel size and pixmap/paintable icons by size request."""
            storage = image.get_storage_type()
            if storage in (self.gtk.ImageType.ICON_NAME, self.gtk.ImageType.GICON):
                if image.get_pixel_size() != size:
                    image.set_pixel_size(size)
            elif storage == self.gtk.ImageType.PAINTABLE:
                if image.get_size_request() != (size, size):
                    image.set_size_request(size, size)
                    image.set_halign(self.gtk.Align.CENTER)
                    image.set_valign(self.gtk.Align.CENTER)

        def _normalize_widget(self, widget, in_button, m):
            """Applies the given icon size and button height to a widget tree."""
            gtk = self.gtk
            if isinstance(widget, gtk.Popover):
                return
            if any(widget.has_css_class(name) for name in SELF_SIZED):
                return  # these size their own icons from the panel height

            if isinstance(widget, gtk.Image):
                self._size_image(widget, m["icon_size"])
                return
            if isinstance(widget, (gtk.Button, gtk.MenuButton)):
                in_button = True
                h = m["button_height"]
                w = -1 if self._has_label(widget) else m.get("button_width", h)
                if widget.get_size_request() != (w, h):
                    widget.set_size_request(w, h)
                widget.set_valign(gtk.Align.CENTER)
            if isinstance(widget, gtk.MenuButton):
                if widget.get_direction() != gtk.ArrowType.UP:
                    widget.set_direction(gtk.ArrowType.UP)
                # A menu button opens its popover without calling popup().
                popover = widget.get_popover()
                if popover is not None and not popover.get_visible():
                    self._place_popover(popover)
            child = widget.get_first_child()
            while child is not None:
                self._normalize_widget(child, in_button, m)
                child = child.get_next_sibling()

        def _box(self, css_class, hexpand=False, spacing=0):
            box = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, spacing)
            box.add_css_class(css_class)
            box.set_hexpand(hexpand)
            box.set_valign(self.gtk.Align.FILL)
            return box

        def _build(self):
            from src.core.panel_mode import is_quiet_style

            o = self.obj
            o.single_panel_box_start = self._box("single-panel-start", spacing=4)
            # Not expanding: a CenterBox gives the center its natural width and keeps
            # it in the middle of the panel.
            o.single_panel_box_center = self._box("single-panel-center", False, 2)
            o.single_panel_box_center.set_halign(self.gtk.Align.CENTER)
            o.single_panel_box_end = self._box("single-panel-end", spacing=4)
            # Every tray plugin has a slot here, also the ones showing nothing now;
            # without spacing those leave no gap.
            spacing = 0 if is_quiet_style(self._config_handler) else 2
            o.single_panel_box_systray = self._box(
                "single-panel-systray", spacing=spacing
            )
            o.single_panel_box_buttons = self._box(
                "single-panel-buttons", spacing=spacing
            )
            # Next to the last slot of the panel: reserved for the clock.
            o.single_panel_box_clock = self._box("single-panel-clock", spacing=0)
            # Very last slot (right edge): the thin show desktop strip, which is
            # left out of the size normalizer so it keeps its own width.
            o.single_panel_box_show_desktop = self._box(
                "single-panel-show-desktop", spacing=0
            )

            right = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 0)
            right.add_css_class("single-panel-right")
            right.set_valign(self.gtk.Align.FILL)
            for child in (
                o.single_panel_box_end,
                o.single_panel_box_systray,
                o.single_panel_box_buttons,
                o.single_panel_box_clock,
                o.single_panel_box_show_desktop,
            ):
                right.append(child)

            full = self.gtk.CenterBox()
            full.add_css_class("single-panel-full")
            full.set_hexpand(True)
            full.set_start_widget(o.single_panel_box_start)
            full.set_center_widget(o.single_panel_box_center)
            full.set_end_widget(right)
            o.single_panel_box_full = full
            self.main_widget = (full, "set_child")

        def _alias_classic_names(self):
            o = self.obj
            aliases = {
                "left": o.single_panel_box_start,
                "widgets_left": o.single_panel_box_start,
                "top": o.single_panel_box_start,
                "center": o.single_panel_box_center,
                "right": o.single_panel_box_end,
                "bottom": o.single_panel_box_end,
                "systray": o.single_panel_box_systray,
                "for_buttons": o.single_panel_box_buttons,
                "full": o.single_panel_box_full,
            }
            for prefix in ("top", "bottom"):
                for suffix, widget in aliases.items():
                    setattr(o, f"{prefix}_panel_box_{suffix}", widget)

    return SinglePanelPlugin
