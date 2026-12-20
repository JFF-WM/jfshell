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


def get_plugin_class():
    from src.core.panel_mode import is_single_mode, single_panel_metrics
    from src.plugins.core._base import BasePlugin

    class ClockPlugin(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.clock_button = None
            self.clock_box = None
            self.clock_label = None
            self.update_timeout_id = None
            self.add_hint(
                ["Configuration for the Clock plugin display."],
                None,
            )
            self.date_format = None
            self.font_px = 0
            if is_single_mode(panel_instance):
                metrics = single_panel_metrics(panel_instance.config_handler)
                self.font_px = clock_font_px(metrics["button_height"])
                # The single panel is short, so the date goes below the time.
                self.time_format = self.get_plugin_setting_add_hint(
                    ["single_time_format"],
                    "%H:%M",
                    "The strftime format of the first line of the clock. Example: %H:%M",
                )
                self.date_format = self.get_plugin_setting_add_hint(
                    ["single_date_format"],
                    "%d %b",
                    "The strftime format of the line below the time; empty for none. Example: %a, %d %b",
                )
            else:
                self.time_format = self.get_plugin_setting_add_hint(
                    ["format"],
                    "%d %b %H:%M",
                    "The datetime format string (strftime) used to display the time. Example: %A, %B %d, %Y",
                )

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
            self.clock_label.set_justify(self.gtk.Justification.CENTER)
            if self.font_px:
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
