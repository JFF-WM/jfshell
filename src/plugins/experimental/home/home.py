from src.shared.i18n import tr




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
        "version": "1.1.0",
        "enabled": True,
        "container": "background",
        "deps": ["css_generator", "calendar"],
        "description": (
            "Home page of the clock popover: user card, now playing, power "
            "profile, quick toggles (Wi-Fi, Bluetooth, airplane mode, "
            "caffeine, night light) and screen brightness (jff brightness IPC)."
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
    from src.shared import theme_mode, user_picture
    from src.shared.dbus_helpers import DbusHelpers
    from ._brightness import (
        BACKLIGHT,
        DDC,
        ERROR,
        average_level,
        clamp_percent,
        parse_reply,
        percent_label,
        short_monitor_name,
        slider_monitors,
    )
    from ._home_info import (
        PROFILE_ICONS,
        media_texts,
        next_profile,
        on_off,
        parse_active_ssid,
        parse_bluetooth_powered,
        parse_profile_list,
        parse_radio_enabled,
        parse_uptime,
        pick_player,
        profile_label,
        uptime_line,
        wifi_status,
    )
    from ._panel_icons import count_text, describe, tooltip
    from ._radios import airplane_active, enabled_kinds, read_radios

    PAGE_ID = "home"
    NOW_PLAYING_PAGE = "now_playing"
    UPTIME_FILE = "/proc/uptime"
    UPTIME_SECONDS = 30
    TILE_ORDER = (
        "wifi",
        "bluetooth",
        "airplane",
        "caffeine",
        "night_light",
        "profile",
    )
    # Shown beside the player instead of in the grid.
    TOP_TILE = "profile"
    # Monitors listed at once when the brightness card is open, more scroll.
    BRIGHTNESS_ROWS_SHOWN = 3
    BRIGHTNESS_ROW_HEIGHT = 40
    # rfkill often lives in sbin, which a user's PATH may not include.
    RFKILL = shutil.which("rfkill") or shutil.which("rfkill", path="/usr/sbin:/sbin")
    PR_SET_PDEATHSIG = 1
    ICONS_PER_ROW = 7
    OVERFLOW_ID = "org.jfshell.plugin.overflow_indicator"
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
            self._timers = {"uptime": 0, "state": 0}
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
            self._state_busy = False
            self._media_busy = False
            self._media_active = False
            self._build_page()
            added = self.calendar.add_page(
                PAGE_ID,
                [self.main_icon, "user-home-symbolic", "go-home-symbolic"],
                tr("Home"),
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
            self.main_icon = self.setting(["main_icon"])
            self.card_background = self.setting(["card_background"])
            self.show_brightness = bool(
                self.setting(["brightness", "enabled"])
            )
            self.refresh_seconds = max(
                2,
                int(
                    self.setting(["timing", "refresh_seconds"])
                ),
            )
            self.commands = {
                "caffeine": self.setting(["commands", "caffeine"]),
                "night_light": self.setting(["commands", "night_light"]),
            }

        # ------------------------------------------------------------- build
        def _build_page(self):
            """Constructs the page: user card, media, power profile, tiles, brightness."""
            Gtk = self.gtk
            self.page_root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.page_root.add_css_class("home-page")
            self.page_root.set_size_request(480, -1)
            for side in ("top", "bottom", "start", "end"):
                getattr(self.page_root, f"set_margin_{side}")(12)
            self.page_root.append(self._build_user_card())

            tiles = self._build_tiles()
            cards = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            cards.set_homogeneous(True)
            cards.append(self._build_media_card())
            cards.append(self.tiles[TOP_TILE]["button"])
            self.page_root.append(cards)
            self.page_root.append(tiles)
            if self.show_brightness:
                self.page_root.append(self._build_brightness_card())
            self.page_root.append(self._build_panel_icons())

        # ------------------------------------------------------ panel icons
        def _build_panel_icons(self):
            """Card with a button for each icon of the panel's tray, filled when
            the page is shown: other plugins start after this one."""
            Gtk = self.gtk
            self.icons_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            self.icons_card.add_css_class("home-card")
            self.icons_card.add_css_class("home-panel-icons")
            self.icons_card.set_visible(False)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            text.set_valign(Gtk.Align.CENTER)
            text.set_hexpand(True)
            title = Gtk.Label(label=tr("Panel icons"), xalign=0)
            title.add_css_class("home-tile-label")
            self.icons_count = Gtk.Label(xalign=0)
            self.icons_count.add_css_class("home-tile-status")
            text.append(title)
            text.append(self.icons_count)
            self.icons_card.append(text)
            self.icons_grid = Gtk.Grid(column_spacing=8, row_spacing=8)
            self.icons_grid.set_valign(Gtk.Align.CENTER)
            self.icons_card.append(self.icons_grid)
            self._icons_listed = None
            return self.icons_card

        def _refresh_panel_icons(self) -> None:
            """Lists the icons the tray has now."""
            tray = self.plugin_loader.tray
            ids = [i for i in tray.slots if i in self.plugins and i != OVERFLOW_ID]
            self.icons_card.set_visible(bool(ids))
            if ids != self._icons_listed:
                self._icons_listed = ids
                while child := self.icons_grid.get_first_child():
                    self.icons_grid.remove(child)
                self.icon_buttons = {}
                for i, plugin_id in enumerate(ids):
                    button = self.gtk.Button()
                    button.add_css_class("home-panel-icon")
                    button.connect("clicked", self._on_panel_icon, plugin_id)
                    self.add_cursor_effect(button)
                    self.icons_grid.attach(
                        button, i % ICONS_PER_ROW, i // ICONS_PER_ROW, 1, 1
                    )
                    self.icon_buttons[plugin_id] = button
            for plugin_id, button in self.icon_buttons.items():
                meta = self.plugin_loader._meta_cache.get(plugin_id, {})
                label, icon = describe(plugin_id, meta.get("name", ""))
                shown = tray.is_shown(plugin_id)
                button.set_icon_name(icon)
                button.set_tooltip_text(tooltip(label, shown, tray.is_waiting(plugin_id)))
                if shown:
                    button.add_css_class("home-panel-icon-shown")
                else:
                    button.remove_css_class("home-panel-icon-shown")
            self.icons_count.set_label(
                count_text([tray.is_shown(plugin_id) for plugin_id in ids])
            )

        def _on_panel_icon(self, _button, plugin_id: str) -> None:
            tray = self.plugin_loader.tray
            tray.set_shown(plugin_id, not tray.is_shown(plugin_id))
            self._refresh_panel_icons()

        # ------------------------------------------------------- brightness
        # One row per monitor (names from jff's ``outputs``, passed as
        # MONITOR), or a single row for a laptop backlight, which ignores the
        # monitor. Each row keeps its own state:
        #   monitor  output name, or None (backlight / no names known)
        #   kind     BACKLIGHT, DDC or None until jff answered for it
        #   level    real level (backlight) or our own guess (DDC), or None
        #   serial   bumped by every user move, older replies are ignored
        #   timer    pending debounce source, 0 when none
        # With several monitors the card shows one slider for all of them; the
        # arrow opens the list, so the page keeps its size however many there are.
        def _build_brightness_card(self):
            """Card holding the brightness rows, filled once jff answered."""
            Gtk = self.gtk
            self.brightness_card = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=2
            )
            self.brightness_card.add_css_class("home-card")
            self.brightness_card.add_css_class("home-brightness")
            self.brightness_card.set_visible(False)

            self.brightness_all = self._build_brightness_line(
                tr("All displays"),
                tr("Brightness of every display"),
                self._on_all_moved,
            )
            self.brightness_arrow = Gtk.Image()
            self.brightness_toggle = Gtk.Button()
            self.brightness_toggle.set_child(self.brightness_arrow)
            self.brightness_toggle.add_css_class("home-brightness-toggle")
            self.brightness_toggle.set_valign(Gtk.Align.CENTER)
            self.brightness_toggle.connect(
                "clicked",
                lambda *_: self._open_brightness(not self.brightness_list.get_visible()),
            )
            self.add_cursor_effect(self.brightness_toggle)
            self.brightness_all["line"].append(self.brightness_toggle)
            self.brightness_card.append(self.brightness_all["box"])

            self.brightness_rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.brightness_list = Gtk.ScrolledWindow()
            self.brightness_list.set_policy(
                Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
            )
            self.brightness_list.set_child(self.brightness_rows_box)
            self.brightness_card.append(self.brightness_list)
            self._open_brightness(False)
            return self.brightness_card

        def _open_brightness(self, is_open: bool) -> None:
            """Shows or hides the slider of each monitor. A single one always shows."""
            several = len(self._brightness_rows) > 1
            self.brightness_all["box"].set_visible(several)
            shown = min(len(self._brightness_rows), BRIGHTNESS_ROWS_SHOWN)
            self.brightness_list.set_min_content_height(shown * BRIGHTNESS_ROW_HEIGHT)
            self.brightness_list.set_visible(is_open or not several)
            self.brightness_arrow.set_from_icon_name(
                "pan-up-symbolic" if is_open else "pan-down-symbolic"
            )
            self.brightness_toggle.set_tooltip_text(
                tr("Hide the list") if is_open else tr("Set each display on its own")
            )
            self._refresh_all_displays(move=False)

        def _build_brightness_line(self, title, tooltip, on_moved):
            """Icon, name, slider (1..100), level and an error line."""
            Gtk = self.gtk
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            line.set_size_request(-1, BRIGHTNESS_ROW_HEIGHT)
            icon = Gtk.Image.new_from_icon_name(
                self.calendar.resolve_icon(
                    ["display-brightness-symbolic", "brightness-display-symbolic"]
                )
            )
            icon.set_pixel_size(18)
            line.append(icon)
            if title:
                name = Gtk.Label(label=title, xalign=0)
                name.set_width_chars(11)
                name.set_max_width_chars(11)
                name.set_ellipsize(self.pango.EllipsizeMode.END)
                name.add_css_class("home-brightness-monitor")
                line.append(name)
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1)
            scale.set_draw_value(False)
            scale.set_hexpand(True)
            scale.set_value(100)
            scale.set_tooltip_text(tooltip)
            scale.add_css_class("home-brightness-scale")
            line.append(scale)
            value = Gtk.Label(xalign=1)
            value.set_width_chars(5)
            value.set_visible(False)
            value.add_css_class("home-brightness-value")
            line.append(value)
            error = Gtk.Label(xalign=0)
            error.set_wrap(True)
            error.add_css_class("home-brightness-error")
            error.add_css_class("dim-label")
            error.set_visible(False)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(line)
            box.append(error)
            row = {
                "box": box,
                "line": line,
                "scale": scale,
                "value": value,
                "error": error,
                "syncing": False,
            }
            scale.connect("value-changed", on_moved, row)
            return row

        def _build_brightness_row(self, monitor):
            """The slider of one monitor with its state."""
            row = self._build_brightness_line(
                short_monitor_name(monitor) if monitor else "",
                tr("Brightness of {monitor}", monitor=monitor)
                if monitor
                else tr("Screen brightness"),
                self._on_brightness_moved,
            )
            row.update(monitor=monitor, kind=None, level=None, serial=0, timer=0)
            return row

        def _show_level(self, row, percent, kind) -> None:
            """The level beside a slider, nothing while it is unknown."""
            text = percent_label(percent, kind)
            row["value"].set_text(text)
            row["value"].set_visible(bool(text))

        def _place_slider(self, row, percent) -> None:
            """Moves a slider without treating it as a move of the user."""
            row["syncing"] = True
            try:
                row["scale"].set_value(percent)
            finally:
                row["syncing"] = False

        def _refresh_all_displays(self, move: bool = True) -> None:
            """The slider for every monitor follows the ones of the list."""
            rows = [
                r for r in self._brightness_rows.values() if r["scale"].get_sensitive()
            ]
            everything = self.brightness_all
            everything["scale"].set_sensitive(bool(rows))
            level = average_level([row["level"] for row in rows])
            if move and level is not None:
                self._place_slider(everything, level)
            self._show_level(everything, level, DDC)
            errors = [
                f"{short_monitor_name(row['monitor'] or '')}: {row['error'].get_text()}"
                for row in self._brightness_rows.values()
                if row["error"].get_text()
            ]
            everything["error"].set_text("\n".join(errors))
            everything["error"].set_visible(bool(errors))

        def _on_all_moved(self, scale, row) -> None:
            """The slider for every monitor was moved by the user."""
            if row["syncing"]:
                return
            percent = scale.get_value()
            for monitor_row in self._brightness_rows.values():
                if monitor_row["scale"].get_sensitive():
                    self._place_slider(monitor_row, percent)
                    self._move_brightness(monitor_row, percent)
            self._refresh_all_displays(move=False)

        def _request_brightness(self) -> None:
            """Page opened: list the monitors and read what is cheap to read.

            The monitor list is fetched every time (hotplug). Until the backend
            is known, monitors are probed with ``get`` one by one until one
            answers; a DDC answer ends the probing, since every further DDC
            read takes seconds and brings no level. A backlight is read on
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
            while (child := self.brightness_rows_box.get_first_child()) is not None:
                self.brightness_rows_box.remove(child)
            rows = {}
            for monitor in monitors:
                row = self._brightness_rows.get(monitor) or self._build_brightness_row(
                    monitor
                )
                rows[monitor] = row
                self.brightness_rows_box.append(row["box"])
            self._brightness_rows = rows
            self.brightness_card.set_visible(bool(rows))
            self._open_brightness(False)

        def _brightness_call(self, row, action: str, percent, serial: int) -> None:
            """Thread: one jff brightness command; the reply goes to the GTK thread."""
            reply = parse_reply(self.ipc.brightness(action, percent, row["monitor"]))
            self.schedule_in_gtk_thread(
                self._apply_brightness_reply, row, action, reply, serial
            )

        def _apply_brightness_reply(self, row, action: str, reply, serial: int) -> None:
            if reply.kind == ERROR:
                row["error"].set_text(reply.error)
                # With several monitors the first slider shows the errors of all.
                row["error"].set_visible(len(self._brightness_rows) == 1)
                if action == "get":
                    # Nothing to control there (no ddcutil, no DDC/CI answer...).
                    row["scale"].set_sensitive(False)
                self._refresh_all_displays()
                return
            row["error"].set_text("")
            row["error"].set_visible(False)
            row["scale"].set_sensitive(True)
            row["kind"] = reply.kind
            # A move made after this command was sent wins over its answer.
            if reply.kind == BACKLIGHT and serial == row["serial"]:
                row["level"] = reply.percent
                self._place_slider(row, reply.percent)
            self._show_level(row, row["level"], row["kind"])
            self._refresh_all_displays(move=not self._brightness_pending())

        def _brightness_pending(self) -> bool:
            """True while a move is waiting to be sent, so a slider being
            dragged is left where the user holds it."""
            return any(row["timer"] for row in self._brightness_rows.values())

        def _on_brightness_moved(self, scale, row) -> None:
            """The slider of one monitor was moved by the user."""
            if row["syncing"]:
                return
            self._move_brightness(row, scale.get_value())
            self._refresh_all_displays()

        def _move_brightness(self, row, percent) -> None:
            """Shows the new level at once and sends it after a pause."""
            row["level"] = clamp_percent(percent)
            row["serial"] += 1
            kind = row["kind"] or self._brightness_backend or BACKLIGHT
            self._show_level(row, row["level"], kind)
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

        def _build_user_card(self):
            """Card with avatar, user, host, versions and uptime over an optional image."""
            Gtk = self.gtk
            card = Gtk.Overlay()
            card.add_css_class("home-user-card")
            card.set_size_request(-1, 72)
            card.set_overflow(Gtk.Overflow.HIDDEN)
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            if self.card_background and self.os.path.isfile(
                self.os.path.expanduser(self.card_background)
            ):
                picture.set_filename(self.os.path.expanduser(self.card_background))
            card.set_child(picture)

            content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            content.set_valign(Gtk.Align.CENTER)
            content.set_margin_start(16)
            content.set_margin_end(16)
            user = self.glib.get_user_name()
            avatar = self.adw.Avatar.new(48, user, True)
            user_picture.show_on(avatar)
            content.append(avatar)

            lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            lines.set_valign(Gtk.Align.CENTER)
            name = Gtk.Label(label=f"{user}@{self.glib.get_host_name()}", xalign=0)
            name.add_css_class("home-user-name")
            details = Gtk.Label(
                label=f"{self._shell_version()} · {self._compositor_name()}", xalign=0
            )
            self.uptime_label = Gtk.Label(xalign=0)
            for label in (name, details, self.uptime_label):
                label.set_ellipsize(self.pango.EllipsizeMode.END)
                lines.append(label)
            for label in (details, self.uptime_label):
                label.add_css_class("home-user-line")
            lines.set_hexpand(True)
            content.append(lines)
            content.append(self._build_mode_button())
            card.add_overlay(content)
            self._refresh_uptime()
            return card

        def _build_mode_button(self):
            """Round button that switches between dark and light mode."""
            self.mode_button = self.gtk.Button()
            self.mode_button.add_css_class("home-mode-button")
            self.mode_button.set_valign(self.gtk.Align.CENTER)
            self.mode_button.connect("clicked", self._on_mode_clicked)
            self.add_cursor_effect(self.mode_button)
            css = self.plugins["css_generator"]
            css.add_mode_listener(self._show_mode)
            self._show_mode(css.mode())
            return self.mode_button

        def _show_mode(self, mode: str) -> None:
            """The button shows what a click brings: the sun while it is dark."""
            dark = mode == theme_mode.DARK
            self.mode_button.set_icon_name(
                "tabler-sun-symbolic" if dark else "tabler-moon-symbolic"
            )
            self.mode_button.set_tooltip_text(
                tr("Switch to light mode") if dark else tr("Switch to dark mode")
            )

        def _on_mode_clicked(self, _button) -> None:
            css = self.plugins["css_generator"]
            dark = css.mode() == theme_mode.DARK
            css.set_mode(theme_mode.LIGHT if dark else theme_mode.DARK)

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
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.set_valign(Gtk.Align.CENTER)
            row.set_margin_start(12)
            row.set_margin_end(12)
            icon = Gtk.Image.new_from_icon_name(
                self.calendar.resolve_icon(
                    ["media-optical-symbolic", "multimedia-player-symbolic"]
                )
            )
            icon.set_pixel_size(28)
            icon.add_css_class("home-media-icon")
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            texts.set_valign(Gtk.Align.CENTER)
            texts.set_hexpand(True)
            self.media_title = Gtk.Label(xalign=0)
            self.media_title.set_ellipsize(self.pango.EllipsizeMode.END)
            self.media_title.set_max_width_chars(14)
            self.media_title.add_css_class("home-media-title")
            self.media_subtitle = Gtk.Label(xalign=0)
            self.media_subtitle.set_ellipsize(self.pango.EllipsizeMode.END)
            self.media_subtitle.set_max_width_chars(14)
            self.media_subtitle.add_css_class("home-media-subtitle")
            texts.append(self.media_title)
            texts.append(self.media_subtitle)
            row.append(icon)
            row.append(texts)
            button = Gtk.Button()
            button.set_child(row)
            button.add_css_class("flat")
            button.add_css_class("home-card")
            button.connect("clicked", self._on_media_clicked)
            self.add_cursor_effect(button)
            self._apply_media(None)
            return button

        def _build_tiles(self):
            """Two column grid of quick toggles. The power profile stays out of it."""
            Gtk = self.gtk
            self.tile_grid = Gtk.Grid()
            self.tile_grid.set_row_spacing(8)
            self.tile_grid.set_column_spacing(8)
            self.tile_grid.set_column_homogeneous(True)
            actions = {
                "wifi": self._toggle_wifi,
                "bluetooth": self._toggle_bluetooth,
                "airplane": self._toggle_airplane,
                "caffeine": lambda *_: self._toggle_process("caffeine"),
                "night_light": lambda *_: self._toggle_process("night_light"),
                "profile": self._toggle_profile,
            }
            for key in TILE_ORDER:
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                image = Gtk.Image()
                image.set_pixel_size(18)
                image.set_valign(Gtk.Align.CENTER)
                image.add_css_class("home-tile-icon")
                texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                texts.set_valign(Gtk.Align.CENTER)
                label = Gtk.Label(xalign=0)
                label.add_css_class("home-tile-label")
                status = Gtk.Label(xalign=0)
                status.add_css_class("home-tile-status")
                for text in (label, status):
                    text.set_ellipsize(self.pango.EllipsizeMode.END)
                    text.set_max_width_chars(18)
                    texts.append(text)
                box.append(image)
                box.append(texts)
                button = Gtk.Button()
                button.set_child(box)
                button.add_css_class("home-tile")
                button.connect("clicked", actions[key])
                self.add_cursor_effect(button)
                self.tiles[key] = {
                    "button": button,
                    "image": image,
                    "label": label,
                    "status": status,
                }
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

        def _tile_info(self, key: str):
            """Visibility, active flag, label, status and icon candidates of a tile."""
            state = self.state
            if key == "wifi":
                enabled = state.get("wifi")
                return (
                    enabled is not None,
                    bool(enabled),
                    "Wi-Fi",
                    wifi_status(bool(enabled), state.get("ssid", "")),
                    ["network-wireless-symbolic", "network-wired-symbolic"],
                )
            if key == "bluetooth":
                powered = state.get("bluetooth")
                return (
                    powered is not None,
                    bool(powered),
                    "Bluetooth",
                    on_off(powered),
                    ["bluetooth-active-symbolic", "bluetooth-symbolic"],
                )
            if key == "airplane":
                return (
                    bool(RFKILL and state.get("radios")),
                    bool(state.get("airplane")),
                    tr("Airplane Mode"),
                    on_off(state.get("airplane")),
                    ["airplane-mode-symbolic", "network-wireless-offline-symbolic"],
                )
            if key == "caffeine":
                return (
                    self._command_available("caffeine"),
                    self._process_running("caffeine"),
                    tr("Caffeine"),
                    on_off(self._process_running("caffeine")),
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
                    tr("Night Light"),
                    on_off(self._process_running("night_light")),
                    ["night-light-symbolic", "weather-clear-night-symbolic"],
                )
            profile = state.get("profile") or ""
            return (
                bool(state.get("profiles")),
                profile not in ("", "balanced"),
                tr("Power Profile"),
                profile_label(profile) if profile else tr("Unknown"),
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
                visible, active, label, status, icons = self._tile_info(key)
                tile = self.tiles[key]
                tile["label"].set_label(label)
                tile["status"].set_label(status)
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
            self.tiles[TOP_TILE]["button"].set_visible(self._tile_visible[TOP_TILE])
            grid_tiles = [key for key in TILE_ORDER if key != TOP_TILE]
            for key in grid_tiles:
                button = self.tiles[key]["button"]
                if button.get_parent() is self.tile_grid:
                    self.tile_grid.remove(button)
            shown = [key for key in grid_tiles if self._tile_visible[key]]
            for position, key in enumerate(shown):
                # The last one of an odd number fills its row.
                alone = position % 2 == 0 and position == len(shown) - 1
                self.tile_grid.attach(
                    self.tiles[key]["button"],
                    position % 2,
                    position // 2,
                    2 if alone else 1,
                    1,
                )

        # ------------------------------------------------------ page hooks
        def _on_page_show(self) -> None:
            """Page visible: refresh everything and keep the page live."""
            self._refresh_panel_icons()
            self._refresh_uptime()
            self._request_state()
            self._request_brightness()
            if not self._timers["uptime"]:
                self._timers["uptime"] = self.glib.timeout_add_seconds(
                    UPTIME_SECONDS, self._on_uptime_tick
                )
            if not self._timers["state"]:
                self._timers["state"] = self.glib.timeout_add_seconds(
                    self.refresh_seconds, self._on_state_tick
                )

        def _on_page_hide(self) -> None:
            """Page hidden: stop polling; a brightness move still waiting for
            its debounce is sent now instead of being dropped."""
            self._flush_brightness(send=True)
            self._stop_timers()
            if self.show_brightness:
                self._open_brightness(False)

        def _stop_timers(self) -> None:
            for name, source in self._timers.items():
                if source:
                    self.glib.source_remove(source)
                    self._timers[name] = 0

        def _on_uptime_tick(self) -> bool:
            self._refresh_uptime()
            return True

        def _on_state_tick(self) -> bool:
            self._request_state()
            return True

        # ---------------------------------------------------------- refresh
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
            """Standard output of a command, empty when it fails or times out.

            In English whatever the session language: nmcli translates its output.
            """
            env = {**self.os.environ, "LC_ALL": "C.UTF-8", "LANGUAGE": "C"}
            try:
                result = self.subprocess.run(
                    args, capture_output=True, text=True, timeout=timeout, env=env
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
        def _on_media_clicked(self, *_) -> None:
            """Opens the media page when a player is active."""
            if self._media_active:
                self.calendar.show_page(NOW_PLAYING_PAGE)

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
                        error = result.stderr.strip() or tr("rfkill failed")
                except (OSError, self.subprocess.TimeoutExpired) as e:
                    error = str(e)
            if error:
                self.logger.error(f"Home: airplane mode: {error}")
                self.schedule_in_gtk_thread(
                    self.notify_send, tr("Airplane mode failed"), error, "dialog-error"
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
            css = self.plugins.get("css_generator")
            if css is not None:
                css.remove_mode_listener(self._show_mode)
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
