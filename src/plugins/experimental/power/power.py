def get_plugin_metadata(_):
    about = (
        "Adds a Power page to the clock popover: battery level, time left, "
        "health and draw, power profiles, laptop screen brightness, peripheral "
        "batteries and low battery notifications."
    )

    return {
        "id": "org.jfshell.plugin.power",
        "name": "Power",
        "version": "1.0.0",
        "enabled": True,
        "container": "background",
        "deps": ["calendar", "css_generator"],
        "description": about,
    }


def get_plugin_class():
    import os
    import shutil

    from src.plugins.core._base import BasePlugin
    from src.plugins.experimental.home._brightness import BACKLIGHT, parse_reply
    from src.plugins.experimental.home._home_info import parse_profile_list
    from ._page import PowerPage
    from ._power_model import (
        icon_candidates,
        read_snapshot,
        summarize,
        warning_level,
    )

    PAGE_ID = "power"
    BACKLIGHT_DIR = "/sys/class/backlight"
    PAGE_REFRESH_SECONDS = 3
    BRIGHTNESS_DEBOUNCE_MS = 150

    class PowerPlugin(BasePlugin):
        """Battery watcher and Power page of the clock popover.

        The battery is polled all the time (for the panel indicator and the low
        battery warnings), and re-read at once on udev ``power_supply`` events.
        Profiles and brightness are only read while the page is visible. Reads
        and commands run on the thread pool, widgets change on the GTK thread.
        """

        def on_start(self):
            """Read the settings, add the page and start watching the battery."""
            self.calendar = None
            self.page = None
            self.listeners = []
            self.summary = None
            self.ready = False
            self.visible = False
            self.busy = False
            self.again = False
            self.warned = 0
            self.was_on_battery = None
            self.poll_source = 0
            self.page_source = 0
            self.brightness_source = 0
            self.brightness_level = None
            self.udev = None
            self.udev_handler = 0
            self.read_settings()

            if "calendar" in self.plugins:
                self.add_power_page()
            else:
                self.logger.error("Calendar plugin is not loaded. No Power page.")

            self.watch_udev()
            self.poll_source = self.glib.timeout_add_seconds(
                self.poll_seconds, self.on_poll_tick
            )
            self.poll()

        def read_settings(self):
            setting = self.get_plugin_setting_add_hint
            self.add_hint(["Settings of the Power page and battery indicator."], None)
            self.poll_seconds = max(
                2,
                int(setting(["poll_seconds"], 15, "Seconds between battery reads.")),
            )
            self.low_percent = int(
                setting(
                    ["notifications", "low_percent"],
                    20,
                    "Battery level that sends a low battery notification. 0 disables it.",
                )
            )
            self.critical_percent = int(
                setting(
                    ["notifications", "critical_percent"],
                    10,
                    "Battery level that sends a critical notification. 0 disables it.",
                )
            )
            self.auto_profile = bool(
                setting(
                    ["auto_profile", "enabled"],
                    False,
                    "Switch the power profile when the charger is plugged or unplugged.",
                )
            )
            self.profile_on_battery = str(
                setting(
                    ["auto_profile", "on_battery"],
                    "power-saver",
                    "Profile used on battery: power-saver, balanced or performance.",
                )
            )
            self.profile_on_ac = str(
                setting(
                    ["auto_profile", "on_ac"],
                    "balanced",
                    "Profile used while plugged in: power-saver, balanced or performance.",
                )
            )

        def add_power_page(self):
            self.calendar = self.plugins["calendar"]
            self.page = PowerPage(
                self.gtk,
                on_profile=self.on_profile,
                on_auto=self.on_auto,
                on_brightness=self.on_brightness,
            )
            self.page.set_auto(self.auto_profile)
            self.calendar.add_page(
                PAGE_ID,
                ["battery-symbolic", "battery-full-symbolic"],
                "Power",
                self.page.root,
                on_show=self.on_page_show,
                on_hide=self.on_page_hide,
            )
            self.plugins["css_generator"].install_css("power.css")

        # ---------------------------------------------------- indicator API
        def add_listener(self, callback):
            """``callback(summary)`` runs on the GTK thread after every read;
            ``summary`` is None on a machine without a battery."""
            self.listeners.append(callback)
            if self.ready:
                callback(self.summary)

        def remove_listener(self, callback):
            if callback in self.listeners:
                self.listeners.remove(callback)

        # -------------------------------------------------------- battery
        def watch_udev(self):
            """React at once to the charger; polling still works without udev."""
            try:
                import pyudev
                from pyudev.glib import MonitorObserver

                monitor = pyudev.Monitor.from_netlink(pyudev.Context())
                monitor.filter_by("power_supply")
                self.udev = MonitorObserver(monitor)
                self.udev_handler = self.udev.connect(
                    "device-event", lambda *_: self.poll()
                )
                monitor.start()
            except Exception as e:
                self.udev = None
                self.logger.warning(f"Power: udev events not available: {e}")

        def on_poll_tick(self):
            self.poll()
            return True

        def poll(self):
            if self.busy:
                self.again = True
                return
            self.busy = True
            self.run_in_thread(self.collect)

        def collect(self):
            """Thread: read sysfs."""
            snapshot = None
            try:
                snapshot = read_snapshot()
            except Exception as e:
                self.logger.error(f"Power: could not read the battery: {e}")
            finally:
                self.schedule_in_gtk_thread(self.apply, snapshot)

        def apply(self, snapshot):
            """GTK thread: update the page, the indicator and the warnings."""
            self.busy = False
            if self.again:
                self.again = False
                self.poll()
            if snapshot is None:
                return
            self.summary = summarize(snapshot)
            self.ready = True
            if self.page:
                names = (
                    icon_candidates(self.summary)
                    if self.summary
                    else ["ac-adapter-symbolic", "battery-symbolic"]
                )
                self.page.update_battery(
                    self.summary, self.calendar.resolve_icon(names)
                )
                self.page.update_devices(snapshot.devices)
            for callback in list(self.listeners):
                try:
                    callback(self.summary)
                except Exception as e:
                    self.logger.error(f"Power: listener failed: {e}")
            self.check_warnings()
            self.apply_auto_profile()

        def check_warnings(self):
            """One notification per threshold each time the battery runs down."""
            level = warning_level(
                self.summary, self.low_percent, self.critical_percent
            )
            if level > self.warned:
                title = "Battery critically low" if level == 2 else "Battery low"
                self.notify_send(
                    title,
                    f"{self.summary.percent}% left. Plug in the charger.",
                    "battery-caution-symbolic",
                )
            # Kept while on battery, so a wobbling reading does not notify twice.
            on_battery = bool(self.summary and self.summary.on_battery)
            self.warned = max(self.warned, level) if on_battery else 0

        # ------------------------------------------------------- profiles
        def apply_auto_profile(self):
            """Switch profile, only when the power source changed."""
            if not self.auto_profile or self.summary is None:
                self.was_on_battery = None
                return
            on_battery = self.summary.on_battery
            if on_battery == self.was_on_battery:
                return
            self.was_on_battery = on_battery
            self.on_profile(
                self.profile_on_battery if on_battery else self.profile_on_ac
            )

        def on_auto(self, value):
            self.auto_profile = bool(value)
            self.set_plugin_setting(["auto_profile", "enabled"], self.auto_profile)
            self.was_on_battery = None
            self.apply_auto_profile()

        def on_profile(self, name):
            self.run_in_thread(self.profile_task, name)

        def profile_task(self, target=None):
            """Thread: optionally set a profile, then read the current one."""
            current, available, error = "", [], ""
            if shutil.which("powerprofilesctl"):
                try:
                    if target:
                        result = self.powerprofiles("set", target)
                        if result.returncode != 0:
                            error = result.stderr.strip() or "Could not set profile"
                            self.logger.error(f"Power: {error}")
                    current = self.powerprofiles("get").stdout.strip()
                    available = parse_profile_list(self.powerprofiles("list").stdout)
                except (OSError, self.subprocess.TimeoutExpired) as e:
                    error = f"powerprofilesctl failed: {e}"
                    self.logger.error(f"Power: {error}")
            self.schedule_in_gtk_thread(self.apply_profiles, current, available, error)

        def powerprofiles(self, *args):
            return self.subprocess.run(
                ["powerprofilesctl", *args], capture_output=True, text=True, timeout=5
            )

        def apply_profiles(self, current, available, error):
            if self.page:
                self.page.update_profiles(current, available)
                self.page.set_error(error)

        # ----------------------------------------------------- brightness
        def read_brightness(self):
            """Thread: the backlight level, None when jff does not give one."""
            reply = parse_reply(self.ipc.brightness("get"))
            percent = reply.percent if reply.kind == BACKLIGHT else None
            self.schedule_in_gtk_thread(self.page.set_brightness, percent)

        def on_brightness(self, percent):
            self.brightness_level = percent
            if self.brightness_source:
                self.glib.source_remove(self.brightness_source)
            self.brightness_source = self.glib.timeout_add(
                BRIGHTNESS_DEBOUNCE_MS, self.send_brightness
            )

        def send_brightness(self):
            self.brightness_source = 0
            self.run_in_thread(self.ipc.brightness, "set", self.brightness_level)
            return False

        def has_backlight(self):
            # Without one jff would fall back to DDC/CI, whose reads show a toast.
            try:
                return bool(os.listdir(BACKLIGHT_DIR))
            except OSError:
                return False

        # ----------------------------------------------------- page hooks
        def on_page_show(self):
            self.visible = True
            self.poll()
            self.run_in_thread(self.profile_task)
            if self.has_backlight():
                self.run_in_thread(self.read_brightness)
            if not self.page_source:
                self.page_source = self.glib.timeout_add_seconds(
                    PAGE_REFRESH_SECONDS, self.on_poll_tick
                )

        def on_page_hide(self):
            self.visible = False
            if self.page_source:
                self.glib.source_remove(self.page_source)
                self.page_source = 0

        def on_disable(self):
            self.on_page_hide()
            for name in ("poll_source", "brightness_source"):
                if getattr(self, name):
                    self.glib.source_remove(getattr(self, name))
                    setattr(self, name, 0)
            if self.udev is not None:
                self.udev.disconnect(self.udev_handler)
                self.udev.enabled = False
                self.udev = None
            self.listeners.clear()
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)

    return PowerPlugin
