def get_plugin_metadata(panel):
    from src.core.panel_mode import is_single_mode

    about = "Displays current date and time in the top panel."

    id = "org.jfshell.plugin.clock"
    default_container = "top-panel-center"
    if is_single_mode(panel):
        # Own slot at the right edge. Not stored, so the classic container the
        # user may have configured is still there when the mode is switched back.
        container = "single-panel-clock"
    else:
        container, id = panel.config_handler.get_plugin_container(
            default_container, id
        )

    return {
        "id": id,
        "name": "Clock",
        "version": "1.0.0",
        "enabled": True,
        "container": container,
        "index": 5,
        "priority": 988,
        "deps": ["css_generator"],
        "description": about,
    }


def format_clock(now, time_format: str, date_format: str = "") -> str:
    """Clock text: the time alone, or the time with the date on a second line."""
    lines = [now.strftime(time_format).title()]
    if date_format:
        lines.append(now.strftime(date_format).title())
    return "\n".join(lines)


def clock_font_px(button_height: int) -> int:
    """Pixel font size at which two clock lines fit a button of the given height."""
    return max(11, min(16, int((button_height - 4) / 2.6)))


def quiet_clock_attrs(pango, text: str, font_px: int):
    """A strong time over a smaller, softer date; digits all as wide as each other."""
    time_end = len(text.split("\n", 1)[0].encode())
    end = len(text.encode())
    attrs = pango.AttrList()

    def put(attr, start, stop):
        attr.start_index, attr.end_index = start, stop
        attrs.insert(attr)

    put(pango.attr_font_features_new("tnum=1"), 0, end)
    put(pango.attr_weight_new(pango.Weight.BOLD), 0, time_end)
    put(pango.attr_size_new_absolute((font_px + 1) * pango.SCALE), 0, time_end)
    put(pango.attr_weight_new(pango.Weight.NORMAL), time_end, end)
    put(pango.attr_size_new_absolute((font_px - 1) * pango.SCALE), time_end, end)
    put(pango.attr_foreground_alpha_new(int(0.68 * 65535)), time_end, end)
    return attrs


def get_plugin_class():
    from src.core.panel_mode import (
        is_quiet_style,
        is_single_mode,
        single_panel_metrics,
    )
    from src.plugins.core._base import BasePlugin

    class ClockPlugin(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.clock_button = None
            self.clock_box = None
            self.clock_label = None
            self.update_timeout_id = None
            self.date_format = None
            self.font_px = 0
            self.quiet = is_quiet_style(panel_instance.config_handler)
            if is_single_mode(panel_instance):
                metrics = single_panel_metrics(panel_instance.config_handler)
                # Its button shows no box in the quiet look, the lines get that room.
                room = metrics["panel_height"] - 4 if self.quiet else metrics["button_height"]
                self.font_px = clock_font_px(room)
                # The single panel is short, so the date goes below the time.
                self.time_format = self.setting(["single_time_format"])
                self.date_format = self.setting(["single_date_format"])
            else:
                self.time_format = self.setting(["format"])

        def on_start(self):
            self.create_clock_widget()

        def create_clock_widget(self):
            """
            Creates and configures the GTK widgets for the clock.
            """
            self.clock_box = self.gtk.Box(orientation=self.gtk.Orientation.HORIZONTAL)
            self.main_widget = (self.clock_box, "append")
            self.clock_box.set_halign(self.gtk.Align.CENTER)
            self.clock_box.set_baseline_position(self.gtk.BaselinePosition.CENTER)
            self.clock_box.add_css_class("clock-box")
            self.clock_button = self.gtk.Button()
            self.clock_button.add_css_class("clock-button")
            self.clock_label = self.gtk.Label()
            self.clock_label.add_css_class("clock-label")
            self.clock_label.set_justify(
                self.gtk.Justification.RIGHT
                if self.quiet
                else self.gtk.Justification.CENTER
            )
            if self.font_px and not self.quiet:
                # Sized from the panel height, so two lines never outgrow the panel.
                attrs = self.pango.AttrList()
                attrs.insert(
                    self.pango.attr_size_new_absolute(self.font_px * self.pango.SCALE)
                )
                self.clock_label.set_attributes(attrs)
            self.clock_button.set_child(self.clock_label)
            self.gtk_helper.add_cursor_effect(self.clock_button)
            self.update_widget_safely(self.clock_box.append, self.clock_button)
            self.update_clock()
            self.schedule_updates()
            self.plugins["css_generator"].install_css("clock.css")

        def update_clock(self):
            """
            Updates the clock label with the current time.
            Returns:
                bool: Always returns True to continue the self.glib timeout.
            """
            try:
                now = self.datetime.datetime.now()
                current_time = format_clock(now, self.time_format, self.date_format)
                self.clock_label.set_label(current_time)  # pyright: ignore
                if self.quiet:
                    self.clock_label.set_attributes(  # pyright: ignore
                        quiet_clock_attrs(self.pango, current_time, self.font_px)
                    )
            except Exception as e:
                self.logger.error(f"Error updating clock: {e}")
            return True

        def schedule_updates(self):
            """
            Schedules a self.glib timeout to update the clock at the start of the next minute.
            """

            def schedule_next_update():
                now = self.datetime.datetime.now()
                seconds_until_next_minute = 60 - now.second
                self.glib.timeout_add_seconds(
                    seconds_until_next_minute, update_and_reschedule
                )

            def update_and_reschedule():
                self.update_clock()
                schedule_next_update()

            schedule_next_update()

        def stop_updates(self):
            """
            Stops the scheduled clock updates by removing the self.glib timeout source.
            """
            if self.update_timeout_id:
                self.glib.source_remove(self.update_timeout_id)
                self.update_timeout_id = None

    return ClockPlugin
