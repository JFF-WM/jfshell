from src.shared.i18n import tr




def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.system_monitor",
        "name": "System Monitor",
        "version": "4.0.0",
        "enabled": True,
        "deps": ["gestures_setup", "css_generator", "calendar"],
        "description": (
            "Page of the clock popover with the CPU load of the last minutes, "
            "memory, graphics card, temperatures and disks."
        ),
    }


def get_plugin_class():
    import shutil

    import psutil
    from gi.repository import Gtk, Pango

    from src.plugins.core._base import BasePlugin
    from ._graph import HistoryGraph
    from ._readings import CRITICAL, WARN, Reader, percent_level
    from ._system_monitor_helper import SystemMonitorHelpers

    PAGE_ID = "system_monitor"
    HISTORY_SECONDS = 120
    MONITOR_APPS = (
        "gnome-system-monitor",
        "missioncenter",
        "resources",
        "plasma-systemmonitor",
        "mate-system-monitor",
        "xfce4-taskmanager",
    )

    def set_level(widget, level: str) -> None:
        for name in (WARN, CRITICAL):
            if name == level:
                widget.add_css_class(name)
            else:
                widget.remove_css_class(name)

    class SystemMonitorPlugin(BasePlugin):
        """
        Threading: the CPU load is read on the GTK thread, because psutil keeps the
        previous reading per thread; the rest is read on the thread pool.

        One timer ticks every ``helper.update_interval`` seconds. While the page is
        hidden it only adds a CPU reading to the graph, or does not run at all when
        ``background_history`` is off.
        """

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.panel = panel_instance

        def on_start(self):
            self.content = None
            self.calendar = None
            self.page_visible = False
            self.timer = 0
            self.reading = False
            self.disk_rows = {}
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add the system monitor page."
                )
                return
            self.calendar = self.plugins["calendar"]
            self.helper = SystemMonitorHelpers(self.panel)
            self.reader = Reader()
            self.background = bool(self.setting(["background_history"]))
            self.interval = self.helper.update_interval
            self.build_content()
            icon = self.gtk_helper.icon_exist(
                self.setting(["main_icon"]), self.setting(["fallback_main_icons"])
            )
            self.calendar.add_page(
                PAGE_ID,
                [icon, "utilities-system-monitor-symbolic"],
                tr("System monitor"),
                self.content,
                on_show=self.on_page_show,
                on_hide=self.on_page_hide,
            )
            self.plugins["css_generator"].install_css("system-monitor.css")
            psutil.cpu_percent()  # the first call only sets the starting point
            if self.background:
                self.start_timer()

        def on_disable(self):
            self.page_visible = False
            self.stop_timer()
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)

        # ---------------------------------------------------------- readings
        def on_page_show(self):
            self.page_visible = True
            self.request_readings()
            if not self.timer:
                self.graph.values.clear()  # it stopped, so there is a hole in time
                psutil.cpu_percent()
                self.start_timer()

        def on_page_hide(self):
            self.page_visible = False
            if not self.background:
                self.stop_timer()

        def start_timer(self):
            self.timer = self.glib.timeout_add_seconds(self.interval, self.on_tick)

        def stop_timer(self):
            if self.timer:
                self.glib.source_remove(self.timer)
                self.timer = 0

        def on_tick(self) -> bool:
            percent = psutil.cpu_percent()
            self.graph.add(percent)
            self.show_percent(self.cpu_value, percent)
            if self.page_visible:
                self.request_readings()
            return True

        def request_readings(self):
            if not self.reading:
                self.reading = True
                self.run_in_thread(self.read)

        def read(self):
            """Thread: a slow disk or card must not freeze the panel."""
            readings = None
            try:
                readings = self.reader.read()
            except Exception as e:
                self.logger.error(f"System monitor could not read the system: {e}")
            finally:
                self.schedule_in_gtk_thread(self.show_readings, readings)

        # ------------------------------------------------------------- build
        def label(self, *css_classes, xalign=0.0):
            label = Gtk.Label(xalign=xalign, css_classes=list(css_classes))
            label.set_ellipsize(Pango.EllipsizeMode.END)
            return label

        def card(self, spacing=4):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
            card.add_css_class("calendar-card")
            return card

        def bar(self):
            bar = Gtk.ProgressBar()
            bar.add_css_class("system-bar")
            return bar

        def line(self, left, right):
            line = Gtk.Box(spacing=8)
            left.set_hexpand(True)
            line.append(left)
            line.append(right)
            return line

        def make_clickable(self, card, tooltip, callback):
            """A click opens a program with more details, and closes the popover."""

            def on_click(*_args):
                self.calendar.popover_calendar.popdown()
                callback()

            card.add_css_class("clickable")
            card.set_tooltip_text(tooltip)
            card.set_cursor_from_name("pointer")
            self.plugins["gestures_setup"].create_gesture(card, 1, on_click)

        def build_content(self):
            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            root.add_css_class("system-page")
            for side in ("top", "bottom", "start", "end"):
                getattr(root, f"set_margin_{side}")(10)
            root.append(self.build_cpu_card())
            pair = Gtk.Box(spacing=10, homogeneous=True)
            pair.append(self.build_memory_card())
            pair.append(self.build_gpu_card())
            root.append(pair)
            self.disks_card = self.card(spacing=10)
            self.disks_card.set_visible(False)
            root.append(self.disks_card)
            self.temps_card = Gtk.Box(spacing=18, visible=False)
            self.temps_card.add_css_class("calendar-card")
            root.append(self.temps_card)

            self.content = Gtk.ScrolledWindow()
            self.content.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.content.set_propagate_natural_height(True)
            self.content.set_max_content_height(int(self.setting(["max_height"])))
            self.content.set_child(root)

        def build_cpu_card(self):
            """The load in large over its graph, which fills the card to its edges."""
            card = self.card(spacing=0)
            card.add_css_class("calendar-today")
            card.add_css_class("system-cpu")
            card.set_overflow(Gtk.Overflow.HIDDEN)
            card.set_vexpand(True)
            title = self.label("system-cpu-title")
            title.set_label("CPU")
            self.cpu_value = self.label("system-cpu-value")
            self.cpu_value.set_label("–")
            self.cpu_temp = self.label("system-cpu-temp", xalign=1.0)
            span = self.label("system-note", xalign=1.0)
            span.set_label(
                tr(
                    "Last {history_seconds} minutes",
                    history_seconds=HISTORY_SECONDS // 60,
                )
            )
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            left.append(title)
            left.append(self.cpu_value)
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            right.append(self.cpu_temp)
            right.append(span)
            head = self.line(left, right)
            head.add_css_class("system-cpu-head")
            self.graph = HistoryGraph(HISTORY_SECONDS // self.interval + 1)
            self.graph.set_vexpand(True)
            card.append(head)
            card.append(self.graph)

            app = next((name for name in MONITOR_APPS if shutil.which(name)), None)
            if app:
                self.make_clickable(
                    card, tr("Open the system monitor"), lambda: self.run_cmd(app)
                )
            return card

        def build_memory_card(self):
            card = self.card()
            title = self.label("system-title")
            title.set_label(tr("Memory"))
            self.memory_note = self.label("system-note", xalign=1.0)
            self.memory_value = self.label("system-value")
            self.memory_bar = self.bar()
            card.append(self.line(title, self.memory_note))
            card.append(self.memory_value)
            card.append(self.memory_bar)
            return card

        def build_gpu_card(self):
            self.gpu_card = card = self.card()
            card.set_visible(False)
            title = self.label("system-title")
            title.set_label(tr("Graphics"))
            self.gpu_title = title
            self.gpu_temp = self.label("system-note", xalign=1.0)
            self.gpu_value = self.label("system-value")
            self.gpu_bar = self.bar()
            self.gpu_note = self.label("system-note")
            card.append(self.line(title, self.gpu_temp))
            card.append(self.gpu_value)
            card.append(self.gpu_bar)
            card.append(self.gpu_note)
            if shutil.which("amdgpu_top"):
                self.make_clickable(
                    card,
                    tr("Open amdgpu_top"),
                    self.helper.open_terminal_with_amdgpu_top,
                )
            return card

        def build_disk_row(self):
            name = self.label("system-title")
            note = self.label("system-note")
            value = self.label("system-percent", xalign=1.0)
            left = Gtk.Box(spacing=8)
            left.append(name)
            left.append(note)
            bar = self.bar()
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            row.append(self.line(left, value))
            row.append(bar)
            self.disks_card.append(row)
            return {"row": row, "name": name, "note": note, "value": value, "bar": bar}

        # -------------------------------------------------------------- show
        def show_percent(self, label, percent, bar=None, level=None):
            level = percent_level(percent) if level is None else level
            label.set_label(f"{percent:.0f}%")
            set_level(label, level)
            if bar is not None:
                bar.set_fraction(min(max(percent / 100, 0), 1))
                set_level(bar, level)

        def show_temperature(self, label, reading):
            label.set_visible(reading is not None)
            if reading is not None:
                label.set_label(f"{reading.celsius:.0f}°")
                label.set_tooltip_text(f"{reading.celsius:.1f} °C")
                set_level(label, reading.level)

        def show_readings(self, readings):
            self.reading = False
            if readings is None or self.content is None:
                return
            used, total, percent = readings.memory
            self.memory_note.set_label(f"{used:.1f} / {total:.0f} GB")
            self.show_percent(self.memory_value, percent, self.memory_bar)
            self.show_temperature(self.cpu_temp, readings.cpu_temp)

            gpu = readings.gpu
            self.gpu_card.set_visible(gpu is not None)
            if gpu is not None:
                # A card at full load is doing its job, so it does not warn.
                self.show_percent(self.gpu_value, gpu.percent, self.gpu_bar, level="")
                self.gpu_note.set_label(
                    f"VRAM {gpu.used_gb:.1f} / {gpu.total_gb:.1f} GB"
                )
                set_level(
                    self.gpu_note,
                    percent_level(100 * gpu.used_gb / gpu.total_gb)
                    if gpu.total_gb
                    else "",
                )
                self.gpu_title.set_tooltip_text(gpu.name)
                self.show_temperature(self.gpu_temp, readings.gpu_temp)

            self.show_disks(readings)
            self.show_other_temperatures(readings)

        def show_disks(self, readings):
            rows = [
                (
                    disk.mountpoint,
                    disk.name,
                    f"{disk.used_gb:.0f} / {disk.total_gb:.0f} GB",
                    disk.percent,
                    percent_level(disk.percent),
                )
                for disk in readings.disks
            ]
            if readings.battery:
                percent, charging = readings.battery
                low = "" if charging else CRITICAL if percent <= 10 else WARN
                rows.append(
                    (
                        "battery",
                        tr("Battery"),
                        tr("Charging") if charging else "",
                        percent,
                        low if percent <= 25 else "",
                    )
                )
            for key in [k for k in self.disk_rows if k not in {r[0] for r in rows}]:
                self.disks_card.remove(self.disk_rows.pop(key)["row"])
            for key, name, note, percent, level in rows:
                if key not in self.disk_rows:
                    self.disk_rows[key] = self.build_disk_row()
                row = self.disk_rows[key]
                row["name"].set_label(name)
                row["name"].set_tooltip_text(key if key.startswith("/") else None)
                row["note"].set_label(note)
                self.show_percent(row["value"], percent, row["bar"], level)
            self.disks_card.set_visible(bool(rows))

        def show_other_temperatures(self, readings):
            temps = list(readings.other_temps)
            if readings.gpu is None and readings.gpu_temp:
                temps.insert(0, readings.gpu_temp._replace(name=tr("Graphics")))
            child = self.temps_card.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                self.temps_card.remove(child)
                child = following
            for reading in temps:
                name = self.label("system-note")
                name.set_label(reading.name)
                value = self.label("system-percent")
                self.show_temperature(value, reading)
                cell = Gtk.Box(spacing=6)
                cell.append(name)
                cell.append(value)
                self.temps_card.append(cell)
            self.temps_card.set_visible(bool(temps))

    return SystemMonitorPlugin
