def get_plugin_metadata(_):
    """Retrieves the metadata for the Home plugin.

    Args:
        _: The panel instance (unused, the plugin lives in the clock popover).

    Returns:
        dict: A dictionary containing plugin identification, requirements, and metadata.
    """
    return {
        "id": "org.jfshell.plugin.home",
        "name": "Home",
        "version": "1.0.0",
        "enabled": True,
        "container": "background",
        "deps": ["css_generator", "calendar"],
        "description": (
            "Home page of the clock popover: user card, now playing, clock and "
            "weather location, quick toggles (Wi-Fi, Bluetooth, airplane mode, "
            "caffeine, night light, Do Not Disturb, power profile), screen "
            "brightness sliders "
            "(jff brightness IPC) and buttons for the panel "
            "settings, the jff compositor settings, the power menu and closing "
            "the popover."
        ),
    }


def get_plugin_class():
    """Returns the Home plugin class definition.

    Returns:
        type: The HomePlugin class inheriting from BasePlugin.
    """
    import ctypes
    import shlex
    import shutil
    import signal
    from importlib import metadata

    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    from src.plugins.core._base import BasePlugin
    from src.shared.dbus_helpers import DbusHelpers
    from ._brightness import (
        BACKLIGHT,
        DDC,
        ERROR,
        clamp_percent,
        parse_reply,
        percent_label,
        short_monitor_name,
        slider_monitors,
    )
    from ._home_info import (
        PROFILE_ICONS,
        location_text,
        media_texts,
        next_profile,
        parse_active_ssid,
        parse_bluetooth_powered,
        parse_profile_list,
        parse_radio_enabled,
        parse_uptime,
        pick_player,
        profile_label,
        uptime_line,
    )
    from ._radios import airplane_active, enabled_kinds, read_radios

    PAGE_ID = "home"
    WEATHER_ID = "org.jfshell.plugin.weather"
    NOW_PLAYING_PAGE = "now_playing"
    WEATHER_PAGE = "weather"
    UPTIME_FILE = "/proc/uptime"
    UPTIME_EVERY_TICKS = 30
    TILE_ORDER = (
        "wifi",
        "bluetooth",
        "airplane",
        "caffeine",
        "night_light",
        "dnd",
        "profile",
    )
    # rfkill often lives in sbin, which a user's PATH may not include.
    RFKILL = shutil.which("rfkill") or shutil.which("rfkill", path="/usr/sbin:/sbin")
    PR_SET_PDEATHSIG = 1
    # A slider drag sends ``brightness set`` this long after the last move.
    BRIGHTNESS_DEBOUNCE_MS = 150

    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
    except OSError:
        libc = None

    def die_with_parent() -> None:
        """Child pre-exec hook: the process gets SIGTERM when the panel dies,
        so a caffeine or night light helper never outlives it."""
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)  # pyright: ignore

    class HomePlugin(BasePlugin):
        """Home page of the clock popover.

        Threading: commands run on the shared thread pool and D-Bus calls on the
        asyncio loop; every widget is changed on the GTK thread through
        schedule_in_gtk_thread. The state is only polled while the page is
        visible.
        """

        def __init__(self, panel_instance):
            """Initializes the Home plugin.

            Args:
                panel_instance: The main panel instance this plugin is attached to.
            """
            super().__init__(panel_instance)

        # ---------------------------------------------------------- startup
        def on_start(self):
            """Builds the page and adds it to the clock popover."""
            self.calendar = None
            self._procs = {"caffeine": None, "night_light": None}
            self._dbus = None
            self._timers = {"clock": 0, "state": 0}
            # Brightness: the backend is None until a monitor answered, then
            # BACKLIGHT or DDC, rows are keyed by monitor name (None = no
            # MONITOR argument). See the brightness section.
            self._brightness_backend = None
            self._brightness_rows = {}
            self._brightness_busy = False
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add Home page."
                )
                return
            self.calendar = self.plugins["calendar"]
            self._read_settings()
            self.state = {}
            self.tiles = {}
            self._tile_visible = {}
            self._ticks = 0
            self._state_busy = False
            self._media_busy = False
            self._media_active = False
            self._build_page()
            added = self.calendar.add_page(
                PAGE_ID,
                [self.main_icon, "user-home-symbolic", "go-home-symbolic"],
                "Home",
                self.page_root,
                on_show=self._on_page_show,
                on_hide=self._on_page_hide,
            )
            if added:
                button = self.calendar.pages[PAGE_ID]["button"]
                button.add_css_class("home-trigger")
                # The Home button leads the sidebar, the other pages follow it.
                self.calendar.sidebar.reorder_child_after(button, None)
            self.plugins["css_generator"].install_css("home.css")

        def _read_settings(self):
            """Reads the plugin settings, registering their hints and defaults."""
            setting = self.get_plugin_setting_add_hint
            self.main_icon = setting(
                ["main_icon"],
                "user-home-symbolic",
                "Icon of the Home button in the clock popover's sidebar.",
            )
            self.card_background = setting(
                ["card_background"],
                "",
                "Path of an image drawn behind the user card. Empty keeps the theme gradient.",
            )
            self.clock_24h = setting(
                ["clock_24h"], True, "Show the time in 24-hour format."
            )
            self.show_brightness = bool(
                setting(
                    ["brightness", "enabled"],
                    True,
                    "Show the screen brightness sliders (jff brightness IPC): one per monitor over DDC/CI, or one for a laptop backlight.",
                )
            )
            self.refresh_seconds = max(
                2,
                int(
                    setting(
                        ["timing", "refresh_seconds"],
                        5,
                        "Seconds between state checks while the Home page is open.",
                    )
                ),
            )
            self.commands = {
                "jff_settings": setting(
                    ["commands", "jff_settings"],
                    "jff-settings",
                    "Command of the Compositor settings button (the jff control center). The button is hidden when the program is not installed.",
                ),
                "lock": setting(
                    ["commands", "lock_screen"],
                    "swaylock",
                    "Command of the Lock entry in the power menu.",
                ),
                "logout": setting(
                    ["commands", "logout"],
                    "jff msg quit",
                    "Command of the Log Out entry in the power menu (quits jff).",
                ),
                "suspend": setting(
                    ["commands", "suspend"],
                    "systemctl suspend",
                    "Command of the Suspend entry in the power menu.",
                ),
                "reboot": setting(
                    ["commands", "reboot"],
                    "reboot",
                    "Command of the Reboot entry in the power menu.",
                ),
                "shutdown": setting(
                    ["commands", "shutdown"],
                    "shutdown -h now",
                    "Command of the Shut Down entry in the power menu.",
                ),
                "caffeine": setting(
                    ["commands", "caffeine"],
                    "systemd-inhibit --what=idle:sleep --who=JFShell --why=Caffeine --mode=block sleep infinity",
                    "Long running command that keeps the system awake while Caffeine is on. It is stopped when Caffeine is turned off.",
                ),
                "night_light": setting(
                    ["commands", "night_light"],
                    "gammastep -O 4500",
                    "Long running command that tints the screen while Night Light is on. It is stopped when Night Light is turned off.",
                ),
            }

        # ------------------------------------------------------------- build
        def _build_page(self):
            """Constructs the page: header, user card, media, clock and tiles."""
            Gtk = self.gtk
            self.page_root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.page_root.add_css_class("home-page")
            self.page_root.set_size_request(480, -1)
            for side in ("top", "bottom", "start", "end"):
                getattr(self.page_root, f"set_margin_{side}")(12)
            self.page_root.append(self._build_header())
            self.page_root.append(self._build_user_card())

            body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            left.set_hexpand(True)
            left.append(self._build_media_card())
            left.append(self._build_clock_card())
            body.append(left)
            body.append(self._build_tiles())
            self.page_root.append(body)
            if self.show_brightness:
                self.page_root.append(self._build_brightness_card())

        # ------------------------------------------------------- brightness
        # One row per monitor (names from jff's ``outputs``, passed as
        # MONITOR), or a single row for a laptop backlight, which ignores the
        # monitor. Each row keeps its own state:
        #   monitor  output name, or None (backlight / no names known)
        #   kind     BACKLIGHT, DDC or None until jff answered for it
        #   level    real level (backlight) or our own guess (DDC), or None
        #   serial   bumped by every user move, older replies are ignored
        #   timer    pending debounce source, 0 when none
        def _build_brightness_card(self):
            """Card holding the brightness rows, filled once jff answered."""
            Gtk = self.gtk
            self.brightness_card = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=6
            )
            self.brightness_card.add_css_class("home-card")
            self.brightness_card.add_css_class("home-brightness")
            self.brightness_card.set_visible(False)
            return self.brightness_card

        def _build_brightness_row(self, monitor):
            """Label (monitor name), icon, slider (1..100), level and an error line."""
            Gtk = self.gtk
            row = {
                "monitor": monitor,
                "kind": None,
                "level": None,
                "serial": 0,
                "timer": 0,
                "syncing": False,
            }
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            icon = Gtk.Image.new_from_icon_name(
                self.calendar.resolve_icon(
                    ["display-brightness-symbolic", "brightness-display-symbolic"]
                )
            )
            icon.set_pixel_size(18)
            line.append(icon)
            if monitor is not None:
                name = Gtk.Label(label=short_monitor_name(monitor), xalign=0)
                name.set_width_chars(8)
                name.set_tooltip_text(monitor)
                name.add_css_class("home-brightness-monitor")
                line.append(name)
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1)
            scale.set_draw_value(False)
            scale.set_hexpand(True)
            scale.set_value(100)
            scale.set_tooltip_text(
                f"Brightness of {monitor}" if monitor else "Screen brightness"
            )
            scale.add_css_class("home-brightness-scale")
            scale.connect("value-changed", self._on_brightness_moved, row)
            value = Gtk.Label(label=percent_label(None, None))
            value.set_width_chars(5)
            value.set_xalign(1)
            value.add_css_class("home-brightness-value")
            line.append(scale)
            line.append(value)
            error = Gtk.Label(xalign=0)
            error.set_wrap(True)
            error.add_css_class("home-brightness-error")
            error.add_css_class("dim-label")
            error.set_visible(False)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.append(line)
            box.append(error)
            row.update(box=box, scale=scale, value=value, error=error)
            return row

        def _request_brightness(self) -> None:
            """Page opened: list the monitors and read what is cheap to read.

            The monitor list is fetched every time (hotplug). Until the backend
            is known, monitors are probed with ``get`` one by one until one
            answers; a DDC answer ends the probing, since every further DDC
            read would only make jff show a toast. A backlight is read on
            every opening, as its reply is quick and exact.
            """
            if not self.show_brightness or self._brightness_busy:
                return
            self._brightness_busy = True
            self.run_in_thread(self._brightness_discover, self._brightness_backend)

        def _brightness_discover(self, backend) -> None:
            """Thread: monitor names plus the probe/refresh replies."""
            names = self.ipc.brightness_monitors()
            replies = {}
            if backend == BACKLIGHT:
                replies[None] = parse_reply(self.ipc.brightness("get"))
            elif backend is None:
                for monitor in names or [None]:
                    reply = parse_reply(self.ipc.brightness("get", None, monitor))
                    replies[monitor] = reply
                    if reply.kind != ERROR:
                        break
            self.schedule_in_gtk_thread(self._apply_discovery, names, replies)

        def _apply_discovery(self, names: list, replies: dict) -> None:
            self._brightness_busy = False
            kinds = {r.kind for r in replies.values()} - {ERROR}
            if BACKLIGHT in kinds:
                self._brightness_backend = BACKLIGHT
            elif DDC in kinds:
                self._brightness_backend = DDC
            self._sync_brightness_rows(slider_monitors(self._brightness_backend, names))
            for monitor, reply in replies.items():
                key = None if self._brightness_backend == BACKLIGHT else monitor
                row = self._brightness_rows.get(key)
                if row is not None:
                    self._apply_brightness_reply(row, "get", reply, row["serial"])

        def _sync_brightness_rows(self, monitors: list) -> None:
            """Rebuilds the rows when the monitor list changed, keeping the state
            of the monitors still there."""
            if list(self._brightness_rows) == monitors:
                return
            for monitor, row in list(self._brightness_rows.items()):
                if monitor not in monitors:
                    if row["timer"]:
                        self.glib.source_remove(row["timer"])
                    del self._brightness_rows[monitor]
            child = self.brightness_card.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                self.brightness_card.remove(child)
                child = following
            rows = {}
            for monitor in monitors:
                row = self._brightness_rows.get(monitor) or self._build_brightness_row(
                    monitor
                )
                rows[monitor] = row
                self.brightness_card.append(row["box"])
            self._brightness_rows = rows
            self.brightness_card.set_visible(bool(rows))

        def _brightness_call(self, row, action: str, percent, serial: int) -> None:
            """Thread: one jff brightness command; the reply goes to the GTK thread."""
            reply = parse_reply(self.ipc.brightness(action, percent, row["monitor"]))
            self.schedule_in_gtk_thread(
                self._apply_brightness_reply, row, action, reply, serial
            )

        def _apply_brightness_reply(self, row, action: str, reply, serial: int) -> None:
            if reply.kind == ERROR:
                row["error"].set_text(reply.error)
                row["error"].set_visible(True)
                if action == "get":
                    # Nothing to control there (no ddcutil, no DDC/CI answer...).
                    row["scale"].set_sensitive(False)
                return
            row["error"].set_visible(False)
            row["scale"].set_sensitive(True)
            row["kind"] = reply.kind
            # A move made after this command was sent wins over its answer.
            if reply.kind == BACKLIGHT and serial == row["serial"]:
                row["level"] = reply.percent
                row["syncing"] = True
                try:
                    row["scale"].set_value(reply.percent)
                finally:
                    row["syncing"] = False
            row["value"].set_text(percent_label(row["level"], row["kind"]))

        def _on_brightness_moved(self, scale, row) -> None:
            """Slider moved by the user: update at once, send after a pause."""
            if row["syncing"]:
                return
            row["level"] = clamp_percent(scale.get_value())
            row["serial"] += 1
            kind = row["kind"] or self._brightness_backend or BACKLIGHT
            row["value"].set_text(percent_label(row["level"], kind))
            if row["timer"]:
                self.glib.source_remove(row["timer"])
            row["timer"] = self.glib.timeout_add(
                BRIGHTNESS_DEBOUNCE_MS, self._send_brightness, row
            )

        def _send_brightness(self, row) -> bool:
            row["timer"] = 0
            if row["level"] is not None:
                self.run_in_thread(
                    self._brightness_call, row, "set", row["level"], row["serial"]
                )
            return False

        def _flush_brightness(self, send: bool) -> None:
            """Ends every pending debounce, sending its value when ``send``."""
            for row in self._brightness_rows.values():
                if row["timer"]:
                    self.glib.source_remove(row["timer"])
                    if send:
                        self._send_brightness(row)
                    row["timer"] = 0

        def _icon_button(self, icons, tooltip, callback):
            """Flat icon button of the header."""
            button = self.gtk.Button.new_from_icon_name(
                self.calendar.resolve_icon(icons)
            )
            button.add_css_class("flat")
            button.add_css_class("home-header-button")
            button.set_tooltip_text(tooltip)
            button.connect("clicked", callback)
            self.add_cursor_effect(button)
            return button

        def _build_header(self):
            """Title with the panel and compositor settings, power and close buttons.

            The two settings buttons use different icons and tooltips: a gear
            for the panel (JFShell) and a display for the compositor (jff).
            """
            Gtk = self.gtk
            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            header.add_css_class("home-header")
            title = Gtk.Label(label="Home", xalign=0)
            title.add_css_class("home-title")
            title.set_hexpand(True)
            header.append(title)
            header.append(
                self._icon_button(
                    [
                        "emblem-system-symbolic",
                        "preferences-system-symbolic",
                        "settings-configure-symbolic",
                    ],
                    "Panel settings (JFShell)",
                    self._on_settings_clicked,
                )
            )
            if self._command_available("jff_settings"):
                header.append(
                    self._icon_button(
                        [
                            "preferences-desktop-display-symbolic",
                            "video-display-symbolic",
                            "display-symbolic",
                        ],
                        "Compositor settings (jff)",
                        self._on_jff_settings_clicked,
                    )
                )
            header.append(self._build_power_button())
            header.append(
                self._icon_button(
                    ["window-close-symbolic"], "Close", lambda *_: self._close_popover()
                )
            )
            return header

        def _build_power_button(self):
            """Menu button with the lock, log out, suspend, reboot and shut down entries."""
            Gtk = self.gtk
            entries = (
                ("Lock", "lock", ["system-lock-screen-symbolic", "lock-symbolic"]),
                ("Log Out", "logout", ["system-log-out-symbolic"]),
                ("Suspend", "suspend", ["system-suspend-symbolic"]),
                ("Reboot", "reboot", ["system-reboot-symbolic"]),
                ("Shut Down", "shutdown", ["system-shutdown-symbolic"]),
            )
            self.power_popover = Gtk.Popover()
            self.power_popover.add_css_class("home-power-popover")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for label, action, icons in entries:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.append(
                    Gtk.Image.new_from_icon_name(self.calendar.resolve_icon(icons))
                )
                row.append(Gtk.Label(label=label, xalign=0))
                button = Gtk.Button()
                button.set_child(row)
                button.add_css_class("flat")
                button.add_css_class("home-power-entry")
                button.connect("clicked", self._on_power_clicked, action)
                self.add_cursor_effect(button)
                box.append(button)
            self.power_popover.set_child(box)
            menu = Gtk.MenuButton()
            menu.set_icon_name(
                self.calendar.resolve_icon(
                    ["system-shutdown-symbolic", "preferences-system-power-symbolic"]
                )
            )
            menu.set_popover(self.power_popover)
            menu.set_tooltip_text("Power")
            menu.set_has_frame(False)
            menu.add_css_class("home-header-button")
            self.add_cursor_effect(menu)
            return menu

        def _build_user_card(self):
            """Card with avatar, user, host, uptime and versions over an optional image."""
            Gtk = self.gtk
            card = Gtk.Overlay()
            card.add_css_class("home-user-card")
            card.set_size_request(-1, 150)
            card.set_overflow(Gtk.Overflow.HIDDEN)
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            if self.card_background and self.os.path.isfile(
                self.os.path.expanduser(self.card_background)
            ):
                picture.set_filename(self.os.path.expanduser(self.card_background))
            card.set_child(picture)

            content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            content.set_valign(Gtk.Align.CENTER)
            content.set_margin_start(20)
            content.set_margin_end(20)
            user = self.glib.get_user_name()
            avatar = self.adw.Avatar.new(72, user, True)
            avatar.add_css_class("home-avatar")
            face = self.pathlib.Path.home() / ".face"
            if face.is_file():
                try:
                    avatar.set_custom_image(
                        self.gdk.Texture.new_from_filename(str(face))
                    )
                except self.glib.Error as e:
                    self.logger.warning(f"Home: could not load {face}: {e}")
            content.append(avatar)

            lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lines.set_valign(Gtk.Align.CENTER)
            name = Gtk.Label(label=user, xalign=0)
            name.add_css_class("home-user-name")
            address = Gtk.Label(label=f"{user}@{self.glib.get_host_name()}", xalign=0)
            self.uptime_label = Gtk.Label(xalign=0)
            shell = Gtk.Label(label=self._shell_version(), xalign=0)
            compositor = Gtk.Label(label=self._compositor_name(), xalign=0)
            lines.append(name)
            for label in (address, self.uptime_label, shell, compositor):
                label.add_css_class("home-user-line")
                lines.append(label)
            content.append(lines)
            card.add_overlay(content)
            self._refresh_uptime()
            return card

        def _shell_version(self) -> str:
            """JFShell with its version when it is installed as a package."""
            try:
                return f"JFShell {metadata.version('jfshell')}"
            except metadata.PackageNotFoundError:
                return "JFShell"

        def _compositor_name(self) -> str:
            """Name of the running compositor."""
            try:
                return str(self.ipc.get_version() or "jff")
            except Exception:
                return "jff"

        def _build_media_card(self):
            """Card with the player in use, it opens the media page."""
            Gtk = self.gtk
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            row.set_valign(Gtk.Align.CENTER)
            row.set_margin_start(16)
            row.set_margin_end(16)
            icon = Gtk.Image.new_from_icon_name(
                self.calendar.resolve_icon(
                    ["media-optical-symbolic", "multimedia-player-symbolic"]
                )
            )
            icon.set_pixel_size(56)
            icon.add_css_class("home-media-icon")
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            texts.set_valign(Gtk.Align.CENTER)
            texts.set_hexpand(True)
            self.media_title = Gtk.Label(xalign=0)
            self.media_title.set_ellipsize(self.pango.EllipsizeMode.END)
            self.media_title.set_max_width_chars(22)
            self.media_title.add_css_class("home-media-title")
            self.media_subtitle = Gtk.Label(xalign=0)
            self.media_subtitle.set_ellipsize(self.pango.EllipsizeMode.END)
            self.media_subtitle.set_max_width_chars(22)
            self.media_subtitle.add_css_class("home-media-subtitle")
            texts.append(self.media_title)
            texts.append(self.media_subtitle)
            row.append(icon)
            row.append(texts)
            button = Gtk.Button()
            button.set_child(row)
            button.set_size_request(-1, 130)
            button.add_css_class("flat")
            button.add_css_class("home-card")
            button.connect("clicked", self._on_media_clicked)
            self.add_cursor_effect(button)
            self._apply_media(None)
            return button

        def _build_clock_card(self):
            """Card with the time, the date and the weather location."""
            Gtk = self.gtk
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            row.set_valign(Gtk.Align.CENTER)
            row.set_margin_start(16)
            row.set_margin_end(16)
            self.time_label = Gtk.Label(xalign=0)
            self.time_label.add_css_class("home-clock-time")
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            texts.set_valign(Gtk.Align.CENTER)
            self.date_label = Gtk.Label(xalign=0)
            self.date_label.add_css_class("home-clock-date")
            location = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            location.append(
                Gtk.Image.new_from_icon_name(
                    self.calendar.resolve_icon(
                        ["weather-few-clouds-symbolic", "weather-clear-symbolic"]
                    )
                )
            )
            self.location_label = Gtk.Label(xalign=0)
            self.location_label.set_ellipsize(self.pango.EllipsizeMode.END)
            self.location_label.set_max_width_chars(22)
            self.location_label.add_css_class("home-clock-location")
            location.append(self.location_label)
            texts.append(self.date_label)
            texts.append(location)
            row.append(self.time_label)
            row.append(texts)
            button = Gtk.Button()
            button.set_child(row)
            button.set_size_request(-1, 90)
            button.add_css_class("flat")
            button.add_css_class("home-card")
            button.connect("clicked", self._on_clock_clicked)
            self.add_cursor_effect(button)
            self._refresh_clock()
            return button

        def _build_tiles(self):
            """Two column grid of quick toggles."""
            Gtk = self.gtk
            self.tile_grid = Gtk.Grid()
            self.tile_grid.set_row_spacing(8)
            self.tile_grid.set_column_spacing(8)
            self.tile_grid.set_column_homogeneous(True)
            self.tile_grid.set_valign(Gtk.Align.START)
            actions = {
                "wifi": self._toggle_wifi,
                "bluetooth": self._toggle_bluetooth,
                "airplane": self._toggle_airplane,
                "caffeine": lambda *_: self._toggle_process("caffeine"),
                "night_light": lambda *_: self._toggle_process("night_light"),
                "dnd": self._toggle_dnd,
                "profile": self._toggle_profile,
            }
            for key in TILE_ORDER:
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                box.set_halign(Gtk.Align.CENTER)
                box.set_valign(Gtk.Align.CENTER)
                image = Gtk.Image()
                image.set_pixel_size(20)
                label = Gtk.Label()
                label.set_ellipsize(self.pango.EllipsizeMode.END)
                label.set_max_width_chars(10)
                label.add_css_class("home-tile-label")
                box.append(image)
                box.append(label)
                button = Gtk.Button()
                button.set_child(box)
                button.set_size_request(92, 76)
                button.add_css_class("home-tile")
                button.connect("clicked", actions[key])
                self.add_cursor_effect(button)
                self.tiles[key] = {"button": button, "image": image, "label": label}
                self._tile_visible[key] = False
            self._render_tiles()
            return self.tile_grid

        # ------------------------------------------------------------ tiles
        def _command_available(self, key: str) -> bool:
            """Whether the program behind a command setting is installed."""
            try:
                program = shlex.split(self.commands[key])[0]
            except (IndexError, ValueError):
                return False
            return shutil.which(program) is not None

        def _process_running(self, key: str) -> bool:
            proc = self._procs.get(key)
            return proc is not None and proc.poll() is None

        def _dnd_client(self):
            """The notification client plugin, None when it is not loaded."""
            return self.plugins.get("notify_client")

        def _tile_info(self, key: str):
            """Visibility, active flag, label and icon candidates of a tile."""
            state = self.state
            if key == "wifi":
                enabled = state.get("wifi")
                return (
                    enabled is not None,
                    bool(enabled),
                    state.get("ssid") or "Wi-Fi",
                    ["network-wireless-symbolic", "network-wired-symbolic"],
                )
            if key == "bluetooth":
                powered = state.get("bluetooth")
                return (
                    powered is not None,
                    bool(powered),
                    "Bluetooth",
                    ["bluetooth-active-symbolic", "bluetooth-symbolic"],
                )
            if key == "airplane":
                return (
                    bool(RFKILL and state.get("radios")),
                    bool(state.get("airplane")),
                    "Airplane Mode",
                    ["airplane-mode-symbolic", "network-wireless-offline-symbolic"],
                )
            if key == "caffeine":
                return (
                    self._command_available("caffeine"),
                    self._process_running("caffeine"),
                    "Caffeine",
                    [
                        "caffeine-cup-full-symbolic",
                        "my-caffeine-on-symbolic",
                        "view-reveal-symbolic",
                    ],
                )
            if key == "night_light":
                return (
                    self._command_available("night_light"),
                    self._process_running("night_light"),
                    "Night Light",
                    ["night-light-symbolic", "weather-clear-night-symbolic"],
                )
            if key == "dnd":
                client = self._dnd_client()
                return (
                    client is not None,
                    client is not None and not client.show_messages,
                    "Do Not Disturb",
                    [
                        "notifications-disabled-symbolic",
                        "preferences-system-notifications-symbolic",
                        "dialog-information-symbolic",
                    ],
                )
            profile = state.get("profile") or ""
            return (
                bool(state.get("profiles")),
                False,
                profile_label(profile),
                [
                    PROFILE_ICONS.get(profile, "power-profile-balanced-symbolic"),
                    "power-profile-balanced-symbolic",
                    "speedometer-symbolic",
                ],
            )

        def _render_tiles(self) -> None:
            """Updates every tile and lays out the visible ones in two columns."""
            changed = False
            for key in TILE_ORDER:
                visible, active, label, icons = self._tile_info(key)
                tile = self.tiles[key]
                tile["label"].set_label(label)
                tile["image"].set_from_icon_name(self.calendar.resolve_icon(icons))
                if active:
                    tile["button"].add_css_class("home-tile-active")
                else:
                    tile["button"].remove_css_class("home-tile-active")
                if visible != self._tile_visible[key]:
                    self._tile_visible[key] = visible
                    changed = True
            if not changed and self.tile_grid.get_first_child() is not None:
                return
            for key in TILE_ORDER:
                button = self.tiles[key]["button"]
                if button.get_parent() is self.tile_grid:
                    self.tile_grid.remove(button)
            position = 0
            for key in TILE_ORDER:
                if self._tile_visible[key]:
                    self.tile_grid.attach(
                        self.tiles[key]["button"], position % 2, position // 2, 1, 1
                    )
                    position += 1

        # ------------------------------------------------------ page hooks
        def _on_page_show(self) -> None:
            """Page visible: refresh everything and keep the page live."""
            self._ticks = 0
            self._refresh_clock()
            self._refresh_uptime()
            self._request_state()
            self._request_brightness()
            if not self._timers["clock"]:
                self._timers["clock"] = self.glib.timeout_add_seconds(1, self._on_tick)
            if not self._timers["state"]:
                self._timers["state"] = self.glib.timeout_add_seconds(
                    self.refresh_seconds, self._on_state_tick
                )

        def _on_page_hide(self) -> None:
            """Page hidden: stop polling; a brightness move still waiting for
            its debounce is sent now instead of being dropped."""
            self._flush_brightness(send=True)
            self._stop_timers()

        def _stop_timers(self) -> None:
            for name, source in self._timers.items():
                if source:
                    self.glib.source_remove(source)
                    self._timers[name] = 0

        def _on_tick(self) -> bool:
            self._ticks += 1
            self._refresh_clock()
            if self._ticks % UPTIME_EVERY_TICKS == 0:
                self._refresh_uptime()
            return True

        def _on_state_tick(self) -> bool:
            self._request_state()
            return True

        # ---------------------------------------------------------- refresh
        def _refresh_clock(self) -> None:
            """Time, date and weather location."""
            now = self.glib.DateTime.new_now_local()
            time_format = "%H:%M" if self.clock_24h else "%I:%M %p"
            self.time_label.set_label(now.format(time_format) or "")
            self.date_label.set_label(now.format("%A, %x") or "")
            self.location_label.set_label(
                location_text(
                    self.get_root_setting([WEATHER_ID, "location", "name"], "")
                )
            )

        def _refresh_uptime(self) -> None:
            """Uptime row of the user card."""
            try:
                with open(UPTIME_FILE, encoding="utf-8") as handle:
                    seconds = parse_uptime(handle.read())
            except OSError:
                seconds = None
            self.uptime_label.set_label(uptime_line(seconds))

        def _request_state(self) -> None:
            """Starts a background check of the system state and the players."""
            if not self._state_busy:
                self._state_busy = True
                self.run_in_thread(self._collect_state)
            if not self._media_busy:
                self._media_busy = True
                self.run_in_async_task(self._collect_media())
            self._render_tiles()

        def _capture(self, args: list[str], timeout: float = 3.0) -> str:
            """Standard output of a command, empty when it fails or times out."""
            try:
                result = self.subprocess.run(
                    args, capture_output=True, text=True, timeout=timeout
                )
            except (OSError, self.subprocess.TimeoutExpired):
                return ""
            return result.stdout

        def _collect_state(self) -> None:
            """Thread: Wi-Fi, Bluetooth, airplane mode and power profile state."""
            state = {}
            try:
                state["radios"] = read_radios()
                state["airplane"] = airplane_active(state["radios"])
                if shutil.which("nmcli"):
                    state["wifi"] = parse_radio_enabled(
                        self._capture(["nmcli", "radio", "wifi"])
                    )
                    state["ssid"] = (
                        parse_active_ssid(
                            self._capture(
                                [
                                    "nmcli",
                                    "-t",
                                    "-f",
                                    "ACTIVE,SSID",
                                    "dev",
                                    "wifi",
                                    "list",
                                    "--rescan",
                                    "no",
                                ]
                            )
                        )
                        if state["wifi"]
                        else ""
                    )
                if shutil.which("bluetoothctl"):
                    state["bluetooth"] = parse_bluetooth_powered(
                        self._capture(["bluetoothctl", "show"])
                    )
                if shutil.which("powerprofilesctl"):
                    state["profile"] = self._capture(
                        ["powerprofilesctl", "get"]
                    ).strip()
                    state["profiles"] = parse_profile_list(
                        self._capture(["powerprofilesctl", "list"])
                    )
            finally:
                self.schedule_in_gtk_thread(self._apply_state, state)

        def _apply_state(self, state: dict) -> None:
            """GTK thread: stores the collected state and redraws the tiles."""
            self._state_busy = False
            self.state.update(state)
            self._render_tiles()

        async def _collect_media(self) -> None:
            """Asyncio thread: the player to show on the media card."""
            chosen = None
            try:
                if self._dbus is None:
                    bus = await MessageBus(bus_type=BusType.SESSION).connect()
                    self._dbus = DbusHelpers(bus)
                players = []
                for name in await self._dbus.get_active_mpris_players():
                    meta = await self._dbus.get_media_metadata(name)
                    if meta:
                        players.append(meta)
                chosen = pick_player(players)
            except Exception as e:
                self.logger.error(f"Home: could not read the media players: {e}")
                self._dbus = None
            self.schedule_in_gtk_thread(self._apply_media, chosen)

        def _apply_media(self, player) -> None:
            """GTK thread: shows the player on the media card."""
            self._media_busy = False
            self._media_active = player is not None
            title, subtitle = media_texts(player)
            self.media_title.set_label(title)
            self.media_subtitle.set_label(subtitle)

        # ---------------------------------------------------------- actions
        def _close_popover(self) -> None:
            """Closes the clock popover that hosts the page."""
            popover = getattr(self.calendar, "popover_calendar", None)
            if popover:
                popover.popdown()

        def _on_settings_clicked(self, *_) -> None:
            """Opens the panel settings (the Control Center window)."""
            control_center = self.plugins.get("control_center")
            if control_center is None:
                self.logger.error("Control Center plugin is not loaded.")
                return
            self._close_popover()
            control_center.do_activate()

        def _on_jff_settings_clicked(self, *_) -> None:
            """Opens jff-settings, the control center of the jff compositor."""
            self._close_popover()
            try:
                self.subprocess.Popen(
                    shlex.split(self.commands["jff_settings"]), start_new_session=True
                )
            except (OSError, ValueError) as e:
                self.logger.error(f"Home: jff settings failed: {e}")

        def _on_power_clicked(self, _button, action: str) -> None:
            """Runs the command of a power menu entry."""
            self.power_popover.popdown()
            self._close_popover()
            try:
                self.subprocess.Popen(shlex.split(self.commands[action]))
            except (OSError, ValueError) as e:
                self.logger.error(f"Home: {action} failed: {e}")

        def _on_media_clicked(self, *_) -> None:
            """Opens the media page when a player is active."""
            if self._media_active:
                self.calendar.show_page(NOW_PLAYING_PAGE)

        def _on_clock_clicked(self, *_) -> None:
            """Opens the weather page."""
            self.calendar.show_page(WEATHER_PAGE)

        def _run_then_refresh(self, args: list[str]) -> None:
            """Thread: runs a command, then checks the state again."""
            self._capture(args, timeout=10.0)
            self.schedule_in_gtk_thread(self._request_state)

        def _toggle_wifi(self, *_) -> None:
            enable = not self.state.get("wifi")
            self.state["wifi"] = enable
            self._render_tiles()
            self.run_in_thread(self._switch_wifi, enable)

        def _switch_wifi(self, enable: bool) -> None:
            """Thread: the Wi-Fi radio, lifting an airplane mode block first."""
            if enable and RFKILL:
                self._capture([RFKILL, "unblock", "wlan"])
            self._run_then_refresh(
                ["nmcli", "radio", "wifi", "on" if enable else "off"]
            )

        def _toggle_bluetooth(self, *_) -> None:
            enable = not self.state.get("bluetooth")
            self.state["bluetooth"] = enable
            self._render_tiles()
            self.run_in_thread(self._switch_bluetooth, enable)

        def _switch_bluetooth(self, enable: bool) -> None:
            """Thread: the adapter power, lifting an airplane mode block first."""
            if enable and RFKILL:
                self._capture([RFKILL, "unblock", "bluetooth"])
            self._run_then_refresh(
                ["bluetoothctl", "power", "on" if enable else "off"]
            )

        def _toggle_airplane(self, *_) -> None:
            """Blocks every radio, or brings back the ones that were on before."""
            radios = self.state.get("radios")
            if not radios or not RFKILL:
                return
            enable = not airplane_active(radios)
            if enable:
                # Saved in the config, so it survives a panel restart.
                self.set_plugin_setting(["airplane", "restore"], enabled_kinds(radios))
                self.set_plugin_setting(
                    ["airplane", "bluetooth_powered"],
                    bool(self.state.get("bluetooth")),
                )
                restore, bluetooth = [], False
                self.state["wifi"] = self.state["bluetooth"] = False
                self.state["ssid"] = ""
            else:
                # Nothing saved (blocked by a hardware key or by hand): all on.
                restore = list(
                    self.get_plugin_setting(["airplane", "restore"], []) or ["all"]
                )
                bluetooth = bool(
                    self.get_plugin_setting(["airplane", "bluetooth_powered"], False)
                )
            self.state["airplane"] = enable
            self._render_tiles()
            self.run_in_thread(self._switch_airplane, enable, restore, bluetooth)

        def _switch_airplane(
            self, enable: bool, restore: list[str], bluetooth: bool
        ) -> None:
            """Thread: runs rfkill, then checks the state again."""
            commands = (
                [["block", "all"]] if enable else [["unblock", k] for k in restore]
            )
            error = ""
            for args in commands:
                try:
                    result = self.subprocess.run(
                        [RFKILL, *args], capture_output=True, text=True, timeout=10
                    )
                    if result.returncode != 0:
                        error = result.stderr.strip() or "rfkill failed"
                except (OSError, self.subprocess.TimeoutExpired) as e:
                    error = str(e)
            if error:
                self.logger.error(f"Home: airplane mode: {error}")
                self.schedule_in_gtk_thread(
                    self.notify_send, "Airplane mode failed", error, "dialog-error"
                )
            elif "bluetooth" in restore and shutil.which("bluetoothctl"):
                # BlueZ may power an unblocked adapter by itself: give it a
                # moment, then put it back the way it was.
                self.time.sleep(1.5)
                self._capture(["bluetoothctl", "power", "on" if bluetooth else "off"])
            self.schedule_in_gtk_thread(self._request_state)

        def _toggle_profile(self, *_) -> None:
            target = next_profile(
                self.state.get("profile", ""), self.state.get("profiles", [])
            )
            if target is None:
                return
            self.state["profile"] = target
            self._render_tiles()
            self.run_in_thread(
                self._run_then_refresh, ["powerprofilesctl", "set", target]
            )

        def _toggle_dnd(self, *_) -> None:
            """Flips Do Not Disturb the way the notification page does."""
            client = self._dnd_client()
            if client is None:
                return
            enable = bool(client.show_messages)
            client.dnd_enabled = enable
            button = getattr(client, "dnd_toggle_btn", None)
            if button is not None:
                button.set_label("Show Notifications" if enable else "Do Not Disturb")
            client.on_dnd_toggled(None, enable)
            self._render_tiles()

        def _toggle_process(self, key: str) -> None:
            """Starts or stops the helper process behind Caffeine or Night Light."""
            if self._process_running(key):
                self._procs[key].terminate()
                self._procs[key] = None
            else:
                try:
                    self._procs[key] = self.subprocess.Popen(
                        shlex.split(self.commands[key]),
                        stdout=self.subprocess.DEVNULL,
                        stderr=self.subprocess.DEVNULL,
                        preexec_fn=die_with_parent if libc else None,
                    )
                except (OSError, ValueError) as e:
                    self.logger.error(f"Home: could not start {key}: {e}")
            self._render_tiles()

        # -------------------------------------------------------- lifecycle
        def on_disable(self) -> None:
            """Stops polling and helpers and takes the page out of the popover."""
            self._stop_timers()
            self._flush_brightness(send=False)
            for key in self._procs:
                if self._process_running(key):
                    self._procs[key].terminate()
                self._procs[key] = None
            if self._dbus is not None:
                self._dbus.bus.disconnect()
                self._dbus = None
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)

    return HomePlugin
