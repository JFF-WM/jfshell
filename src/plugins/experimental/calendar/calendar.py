def get_plugin_metadata(_):
    about = (
        "This plugin adds a calendar popover to the panel, which is "
        "displayed when the user clicks on the clock widget. "
        "The popover has a vertical sidebar where other plugins add their own pages."
    )

    return {
        "id": "org.jfshell.plugin.calendar",
        "name": "Calendar",
        "version": "1.2.0",
        "enabled": True,
        "priority": 1,
        "deps": ["clock", "css_generator"],
        "description": about,
    }


def get_plugin_class():
    """
    The main plugin class entry point. ALL imports are deferred here
    to comply with the JFShell loading architecture.
    Returns:
        type: The CalendarPlugin class.
    """
    import importlib.util
    from datetime import datetime
    from pathlib import Path

    from src.plugins.core._base import BasePlugin
    from src.shared.popover_beside import popup_beside
    from ._calendar_holidays import (
        clean_country,
        format_days_until,
        holiday_on,
        nearest_country,
        next_holiday,
        parse_zone_tab,
    )
    from ._calendar_info import (
        clean_zone_list,
        day_facts,
        world_clocks,
    )
    from ._month import year_progress
    from ._month_view import MonthView, local_format
    from ._weather_model import (
        DEFAULT_LATITUDE,
        DEFAULT_LONGITUDE,
        parse_latitude,
        parse_longitude,
    )

    WEATHER_ID = "org.jfshell.plugin.weather"
    ZONE_TAB_PATHS = (
        Path("/usr/share/zoneinfo/zone.tab"),
        Path("/usr/share/lib/zoneinfo/zone.tab"),
        Path("/usr/lib/zoneinfo/zone.tab"),
    )
    INFO_REFRESH_SECONDS = 15

    class CalendarPlugin(BasePlugin):
        """
        Plugin to integrate a calendar popover with the clock plugin.

        The popover holds a vertical sidebar and a stack of pages. The calendar is
        the first page: a card with today's date beside the month, then the notes
        (the notes plugin attaches them to ``self.grid``) beside the world clocks.
        Other plugins add pages with ``add_page``.

        The date card also names the holiday of the day, or the next one, for the
        country of the weather location (``holidays`` setting to override it).
        It needs the optional ``holidays`` package and shows nothing without it.
        """

        CALENDAR_PAGE = "calendar"
        PAGE_WIDTH = 480
        SIDE_WIDTH = 150

        def __init__(self, panel_instance):
            """
            Initialize the plugin.
            Args:
                panel_instance: The main panel instance provided by the framework.
            """
            super().__init__(panel_instance)

        def setup_calendar(self):
            """Setup the calendar popover."""
            if "clock" not in self.plugin_loader.plugins:
                self.logger.error("Clock plugin is not loaded. Cannot append calendar.")
                return
            clock_plugin = self.plugin_loader.plugins["clock"]
            clock_button = clock_plugin.clock_button
            self.popover_calendar = self._gtk_helper.create_popover(
                clock_button, "calender-popover", has_arrow=False, offset=(0, 5)
            )
            Gtk = self.gtk
            top = Gtk.Box(spacing=self.layout_column_spacing)
            top.append(self.build_today_card())
            top.append(self.build_month_card())

            # The notes plugin attaches its list here.
            self.grid = Gtk.Grid(visible=False)
            bottom = Gtk.Box(spacing=self.layout_column_spacing)
            bottom.set_vexpand(True)
            bottom.append(self.grid)
            bottom.append(self.build_clocks_card())

            self.page_box = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=self.layout_row_spacing
            )
            self.page_box.add_css_class("calendar-page")
            self.page_box.set_size_request(self.PAGE_WIDTH, -1)
            self.page_box.set_margin_top(self.layout_margin_top)
            self.page_box.set_margin_bottom(self.layout_margin_bottom)
            self.page_box.set_margin_start(self.layout_margin_start)
            self.page_box.set_margin_end(self.layout_margin_end)
            self.page_box.append(top)
            self.page_box.append(bottom)
            self.refresh_info()

            self.setup_sidebar()
            self.add_page(
                self.CALENDAR_PAGE,
                ["x-office-calendar-symbolic", "office-calendar-symbolic"],
                "Calendar",
                self.page_box,
                on_show=self.start_info_refresh,
                on_hide=self.stop_info_refresh,
            )
            self.popover_calendar.set_child(self.root_box)
            self.popover_calendar.connect("notify::visible", self.on_visibility_changed)
            clock_button.connect("clicked", self.toggle_calendar)

        def label(self, css_class, wrap=False):
            label = self.gtk.Label(xalign=0)
            label.add_css_class(css_class)
            if wrap:
                label.set_wrap(True)
                label.set_lines(3)
                label.set_ellipsize(self.pango.EllipsizeMode.END)
                label.set_max_width_chars(1)
                label.set_hexpand(True)
            return label

        def build_today_card(self):
            """Today in large, how far the year is and the next holiday."""
            Gtk = self.gtk
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            card.add_css_class("calendar-card")
            card.add_css_class("calendar-today")
            card.set_size_request(self.SIDE_WIDTH, -1)
            card.set_hexpand(False)  # its labels do expand, inside it
            self.today_weekday = self.label("calendar-today-weekday")
            self.today_day = self.label("calendar-today-day")
            self.today_month = self.label("calendar-today-month")
            self.year_left = self.label("calendar-today-left")
            self.year_left.set_vexpand(True)
            self.year_left.set_valign(Gtk.Align.END)
            self.year_bar = Gtk.ProgressBar()
            self.year_bar.add_css_class("calendar-year")
            self.holiday_name = self.label("calendar-holiday-name", wrap=True)
            self.holiday_when = self.label("calendar-holiday-when", wrap=True)
            for widget in (
                self.today_weekday,
                self.today_day,
                self.today_month,
                self.year_left,
                self.year_bar,
                self.holiday_name,
                self.holiday_when,
            ):
                card.append(widget)
            return card

        def build_month_card(self):
            """The month, and a line about the selected day below it."""
            card = self.gtk.Box(orientation=self.gtk.Orientation.VERTICAL, spacing=6)
            card.add_css_class("calendar-card")
            card.set_hexpand(True)
            self.month_view = MonthView(self.holidays_of, self.show_day)
            self.day_line = self.label("calendar-day-line")
            self.day_line.set_ellipsize(self.pango.EllipsizeMode.END)
            card.append(self.month_view)
            card.append(self.day_line)
            return card

        def build_clocks_card(self):
            """The world clocks, one per line."""
            self.clocks_box = self.gtk.Box(orientation=self.gtk.Orientation.VERTICAL)
            self.clocks_box.set_homogeneous(True)
            self.clocks_box.add_css_class("calendar-card")
            self.clocks_box.add_css_class("calendar-clocks")
            self.clocks_box.set_size_request(self.SIDE_WIDTH, -1)
            self.clocks_box.set_hexpand(True)
            return self.clocks_box

        def set_note_days(self, days, has_list) -> None:
            """The notes plugin tells when its reminders are due: ``{date: how many}``."""
            self.month_view.set_note_days(days)
            # Without a list of notes the clocks take the whole row.
            self.grid.set_visible(has_list)
            self.clocks_box.set_hexpand(not has_list)

        def read_location(self):
            """Latitude and longitude of the weather plugin, else its defaults."""
            latitude = parse_latitude(
                self.get_root_setting([WEATHER_ID, "location", "latitude"], None)
            )
            longitude = parse_longitude(
                self.get_root_setting([WEATHER_ID, "location", "longitude"], None)
            )
            if latitude is None or longitude is None:
                return DEFAULT_LATITUDE, DEFAULT_LONGITUDE
            return latitude, longitude

        def refresh_info(self) -> None:
            """Update the date card, the world clocks and the holidays."""
            now = datetime.now().astimezone()
            today = now.date()
            left = day_facts(today).days_left
            unit = "day" if left == 1 else "days"
            self.today_weekday.set_label(local_format(today, "%A"))
            self.today_day.set_label(str(today.day))
            self.today_month.set_label(local_format(today, "%B"))
            self.year_left.set_label(f"{left} {unit} left in {today.year}")
            self.year_bar.set_fraction(year_progress(today))
            if today != self.month_view.today:
                self.month_view.go_to_today()

            child = self.clocks_box.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                self.clocks_box.remove(child)
                child = following
            for clock in world_clocks(self.world_clock_zones, now):
                row = self.gtk.Box(spacing=8)
                city = self.label("calendar-clock-city")
                city.set_label(clock.label)
                city.set_hexpand(True)
                city.set_ellipsize(self.pango.EllipsizeMode.END)
                city.set_tooltip_text(clock.note.capitalize() or None)
                time_label = self.label("calendar-clock-time")
                shift = {"yesterday": " −1", "tomorrow": " +1"}.get(clock.note, "")
                time_label.set_label(clock.time + shift)
                row.append(city)
                row.append(time_label)
                self.clocks_box.append(row)
            self.clocks_box.set_visible(self.clocks_box.get_first_child() is not None)
            self.refresh_holidays(today)

        def zone_spots_list(self):
            """Zones of the tz database with their country, read once."""
            if self.zone_spots is None:
                self.zone_spots = []
                text = ""
                for path in ZONE_TAB_PATHS:
                    try:
                        text = path.read_text(encoding="utf-8")
                        break
                    except OSError:
                        continue
                else:
                    try:
                        from importlib.resources import files

                        text = (files("tzdata.zoneinfo") / "zone.tab").read_text(
                            encoding="utf-8"
                        )
                    except Exception:
                        self.logger.warning(
                            "Calendar: zone.tab not found, the holiday country "
                            "cannot be detected. Set holidays/country."
                        )
                self.zone_spots = parse_zone_tab(text)
            return self.zone_spots

        def holiday_place(self):
            """Country and subdivision whose holidays to show, None when unknown."""
            if self.holidays_module is None:
                return None
            country = clean_country(self.setting(["holidays", "country"]))
            if not country:
                latitude, longitude = self.read_location()
                key = (latitude, longitude)
                if key not in self.country_cache:
                    self.country_cache[key] = (
                        nearest_country(self.zone_spots_list(), latitude, longitude) or ""
                    )
                country = self.country_cache[key]
            if not country:
                return None
            subdivision = self.setting(["holidays", "subdivision"])
            return country, str(subdivision or "").strip().upper()

        def holiday_map(self, country, subdivision, year):
            """Holidays of a year as {date: name}; empty when the library refuses."""
            key = (country, subdivision, year)
            if key not in self.holiday_cache:
                found = {}
                try:
                    found = dict(
                        self.holidays_module.country_holidays(
                            country, subdiv=subdivision or None, years=year
                        )
                    )
                except Exception as e:
                    self.logger.warning(
                        f"Calendar: no holidays for {country} {subdivision} {year}: {e}"
                    )
                self.holiday_cache[key] = found
            return self.holiday_cache[key]

        def format_short_date(self, day) -> str:
            moment = self.glib.DateTime.new_local(day.year, day.month, day.day, 0, 0, 0)
            return (moment.format("%-d %b") if moment else "") or str(day)

        def holidays_of(self, year):
            """Holidays of a year for the place shown, ``{}`` when unknown."""
            place = self.holiday_place()
            return self.holiday_map(*place, year) if place else {}

        def refresh_holidays(self, today) -> None:
            """The holiday of today, else the next one, on the date card."""
            upcoming = {**self.holidays_of(today.year), **self.holidays_of(today.year + 1)}
            found = next_holiday(upcoming, today)
            if found:
                day, name, days = found
                self.holiday_name.set_label(name)
                self.holiday_when.set_label(
                    "Today"
                    if days == 0
                    else f"{self.format_short_date(day)} · {format_days_until(days)}"
                )
            self.holiday_name.set_visible(bool(found))
            self.holiday_when.set_visible(bool(found))

            # The country may have changed with the weather location.
            place = self.holiday_place()
            if place != self.shown_place:
                self.shown_place = place
                self.month_view.render()
            self.show_day(self.month_view.selected)

        def show_day(self, day) -> None:
            """The line below the month: what the selected day is."""
            today = self.month_view.today
            if day == today:
                facts = day_facts(day)
                self.day_line.set_label(
                    f"Week {facts.week} · Day {facts.day_of_year} of the year"
                )
                return
            parts = [local_format(day, "%a, %-d %b")]
            name = holiday_on(self.holidays_of(day.year), day)
            if name:
                parts.append(name)
            notes = self.month_view.note_days.get(day, 0)
            if notes:
                parts.append("1 reminder" if notes == 1 else f"{notes} reminders")
            days = (day - today).days
            if days < 0:
                parts.append("yesterday" if days == -1 else f"{-days} days ago")
            else:
                parts.append(format_days_until(days))
            self.day_line.set_label(" · ".join(parts))

        def start_info_refresh(self) -> None:
            """Page shown: back to today, and keep the clocks ticking while visible."""
            self.month_view.go_to_today()
            self.refresh_info()
            if not self.info_source:
                self.info_source = self.glib.timeout_add_seconds(
                    INFO_REFRESH_SECONDS, self.on_info_tick
                )

        def stop_info_refresh(self) -> None:
            """Page hidden: stop the timer."""
            if self.info_source:
                self.glib.source_remove(self.info_source)
                self.info_source = 0

        def on_info_tick(self) -> bool:
            self.refresh_info()
            return True

        def setup_sidebar(self):
            """Build the popover root: a vertical sidebar next to a stack of pages."""
            self.root_box = self.gtk.Box(orientation=self.gtk.Orientation.HORIZONTAL)
            self.root_box.add_css_class("clock-popover-root")
            self.sidebar = self.gtk.Box(orientation=self.gtk.Orientation.VERTICAL)
            self.sidebar.add_css_class("clock-sidebar")
            self.sidebar.set_spacing(6)
            self.sidebar.set_valign(self.gtk.Align.FILL)
            self.sidebar.set_visible(False)
            self.stack = self.gtk.Stack()
            self.stack.add_css_class("clock-pages")
            self.stack.set_hexpand(True)
            self.stack.set_vexpand(True)
            self.stack.set_hhomogeneous(True)
            self.stack.set_vhomogeneous(True)
            self.stack.set_transition_type(self.gtk.StackTransitionType.CROSSFADE)
            self.stack.set_transition_duration(120)
            self.root_box.append(self.sidebar)
            self.root_box.append(self.stack)

        def resolve_icon(self, icon_names):
            """Return the first icon name the current theme has, else the first name."""
            display = self.gdk.Display.get_default()
            theme = self.gtk.IconTheme.get_for_display(display) if display else None
            for name in icon_names:
                if theme is None or theme.has_icon(name):
                    return name
            return icon_names[0]

        def add_page(
            self, page_id, icon_names, title, widget, on_show=None, on_hide=None
        ) -> bool:
            """
            Add a page to the popover with its button in the sidebar.
            Args:
                page_id: Unique name of the page.
                icon_names: Icon names to try in order for the sidebar button.
                title: Tooltip of the sidebar button.
                widget: The page content.
                on_show: Called (no arguments) each time the page becomes visible.
                on_hide: Called (no arguments) each time the page stops being visible.
            Returns:
                bool: False when the page id is already taken.
            """
            if page_id in self.pages:
                self.logger.warning(f"Popover page '{page_id}' already exists.")
                return False
            button = self.gtk.ToggleButton()
            button.add_css_class("clock-sidebar-button")
            button.set_tooltip_text(title)
            button.set_child(
                self.gtk.Image.new_from_icon_name(self.resolve_icon(icon_names))
            )
            self.gtk_helper.add_cursor_effect(button)
            if self.sidebar_group is None:
                self.sidebar_group = button
            else:
                button.set_group(self.sidebar_group)
            button.connect("toggled", self.on_sidebar_toggled, page_id)
            self.sidebar.append(button)
            self.stack.add_named(widget, page_id)
            self.pages[page_id] = {
                "button": button,
                "widget": widget,
                "on_show": on_show,
                "on_hide": on_hide,
            }
            if self.current_page is None:
                button.set_active(True)
                self.current_page = page_id
                self.stack.set_visible_child_name(page_id)
            self.sidebar.set_visible(len(self.pages) > 1)
            return True

        def remove_page(self, page_id) -> None:
            """Remove a page added with add_page. The calendar page stays."""
            page = self.pages.get(page_id)
            if page is None or page_id == self.CALENDAR_PAGE:
                return
            if self.current_page == page_id:
                self.show_page(self.CALENDAR_PAGE)
            del self.pages[page_id]
            page["button"].set_group(None)
            self.sidebar.remove(page["button"])
            self.stack.remove(page["widget"])
            self.sidebar.set_visible(len(self.pages) > 1)

        def show_page(self, page_id) -> None:
            """Show a page and mark its sidebar button."""
            page = self.pages.get(page_id)
            if page is None:
                return
            page["button"].set_active(True)
            self.activate_page(page_id)

        def open_page(self, page_id, beside=None) -> None:
            """
            Open the popover on a page, for plugins with their own panel button.
            When the popover is already open on that page it closes instead.
            With ``beside`` it opens at that widget and not at the clock.
            """
            if self.popover_calendar is None or page_id not in self.pages:
                return
            if self.popover_calendar.get_visible():
                if self.current_page == page_id:
                    self.popover_calendar.popdown()
                else:
                    self.show_page(page_id)
                return
            self.pending_page = page_id
            if beside is not None:
                popup_beside(self.popover_calendar, beside)
            else:
                self.popover_calendar.popup()

        def on_sidebar_toggled(self, button, page_id) -> None:
            """A sidebar button changed: only the button that became active acts."""
            if button.get_active():
                self.activate_page(page_id)

        def activate_page(self, page_id) -> None:
            """Switch the stack to a page and run the hide and show hooks."""
            if page_id == self.current_page or page_id not in self.pages:
                return
            visible = bool(
                self.popover_calendar and self.popover_calendar.get_visible()
            )
            if visible:
                self.run_page_hook(self.current_page, "on_hide")
            self.current_page = page_id
            self.stack.set_visible_child_name(page_id)
            if visible:
                self.run_page_hook(page_id, "on_show")

        def run_page_hook(self, page_id, hook) -> None:
            """Call a page hook, a failing hook never breaks the popover."""
            page = self.pages.get(page_id)
            callback = page.get(hook) if page else None
            if callback is None:
                return
            try:
                callback()
            except Exception as e:
                self.logger.error(f"Popover page '{page_id}' {hook} failed: {e}")

        def on_visibility_changed(self, popover, _param) -> None:
            """Run the hooks of the current page when the popover opens or closes."""
            if not popover.get_visible():
                self.run_page_hook(self.current_page, "on_hide")
                return
            target, self.pending_page = self.pending_page, None
            if target in self.pages and target != self.current_page:
                self.show_page(target)
            elif target in self.pages:
                self.run_page_hook(target, "on_show")
            elif not self.remember_page and self.current_page != self.CALENDAR_PAGE:
                self.show_page(self.CALENDAR_PAGE)
            else:
                self.run_page_hook(self.current_page, "on_show")

        def on_start(self):
            """
            The primary activation method for the plugin.
            """
            self.popover_calendar = None
            self.shown_place = None
            self.pages = {}
            self.current_page = None
            self.pending_page = None
            self.sidebar_group = None
            self.info_source = 0
            self.zone_spots = None
            self.country_cache = {}
            self.holiday_cache = {}
            self.holidays_module = None
            if importlib.util.find_spec("holidays") is not None:
                self.holidays_module = self.lazy_load_module("holidays")
            else:
                self.logger.info(
                    "Calendar: install the 'holidays' package to show holidays."
                )
            self.world_clock_zones = clean_zone_list(
                self.setting(["world_clocks"])
            )
            self.layout_row_spacing = self.setting(["layout", "row_spacing"])
            self.layout_column_spacing = self.setting(["layout", "column_spacing"])
            self.layout_margin_top = self.setting(["layout", "margin_to_top"])
            self.layout_margin_bottom = self.setting(["layout", "margin_to_bottom"])
            self.layout_margin_start = self.setting(["layout", "margin_from_start"])
            self.layout_margin_end = self.setting(["layout", "margin_from_end"])
            self.remember_page = self.setting(["sidebar", "remember_page"])

            self.setup_calendar()
            self.plugins["css_generator"].install_css("calendar.css")
            self.plugins["css_generator"].install_css("sidebar.css")

        def toggle_calendar(self, *_) -> None:
            """Toggle the calendar popover."""
            if self.popover_calendar and self.popover_calendar.is_visible():
                self.popover_calendar.popdown()
            else:
                self.popover_calendar.popup()  # pyright: ignore

    return CalendarPlugin
