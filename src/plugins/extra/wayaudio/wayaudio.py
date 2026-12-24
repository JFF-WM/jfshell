from src.shared.i18n import tr




def get_plugin_metadata(_):
    return {
        "id": "org.jfshell.plugin.advanced_volume",
        "name": "Advanced Volume Control",
        "version": "3.0.0",
        "deps": ["css_generator", "calendar"],
        "enabled": True,
        "defer_start": True,  # adds a page to the clock popover, nothing at first paint
        "description": (
            "Professional audio manager. Adds an Audio page to the clock popover. "
            "Enable the wayaudio_icon plugin for a systray icon that opens it."
        ),
    }


def get_plugin_class():
    from src.plugins.core._base import BasePlugin
    from gi.repository import Gdk, GLib, Gtk, Pango
    import pulsectl
    import threading
    import time
    from functools import partial
    from ._levels import (
        MAX_PERCENT,
        boost_class,
        boost_css,
        chip_rows,
        hidden_text,
    )

    PAGE_ID = "wayaudio"
    # Changes come in bursts; and the server echoes what a slider here just set.
    SYNC_DELAY_MS = 40
    ECHO_SECONDS = 0.4
    BOOST_COLOR = "#ee9a3a"
    CHIP_CHARS = 24
    CHIP_ROW_CHARS = 62

    class AdvancedVolumePlugin(BasePlugin):
        _sc = None

        @property
        def sc(self):
            """soundcard pulls in numpy and cffi (~90 ms), and is only needed
            when the Audio page lists devices, so import it on first use."""
            if self._sc is None:
                import soundcard

                self._sc = soundcard
            return self._sc

        @sc.setter
        def sc(self, value):
            self._sc = value

        def on_start(self):
            """Initializes the PulseAudio controller and registers settings hints."""
            self.pulse = pulsectl.Pulse("jfshell-volume-mgr")
            self.calendar = None
            self.sw = None
            self.show_ignored = False
            self.watching = None  # the Event that ends the watcher, page shown only
            self.sync_source = 0
            self.touched = 0.0
            self.layout_shown = None
            self.controls = {}
            self.menus = []

            if "css_generator" in self.plugins:
                self.plugins["css_generator"].install_css("wayaudio.css")
                self.plugins["css_generator"].install_css("wayaudio-cards.css")
            self._install_boost_css()

            self.max_name_lenght = self.setting(["name_lenght"])
            self.soundcard_blacklist = self.setting(["soundcard", "blacklist"])
            self.mic_blacklist = self.setting(["microphone", "blacklist"])
            self.ignored_streams = self.setting(["ignored_streams"])

            self.init_page()

        def _install_boost_css(self) -> None:
            self.boost_provider = Gtk.CssProvider()
            self.boost_provider.load_from_data(boost_css(BOOST_COLOR).encode())
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                self.boost_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        def init_page(self) -> None:
            """Build the audio page and add it to the clock popover's sidebar."""
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add the audio page."
                )
                return
            self.calendar = self.plugins["calendar"]
            self.sw = Gtk.ScrolledWindow()
            self.sw.add_css_class("volume-popover-root")
            self.sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.sw.set_propagate_natural_height(True)
            self.sw.set_max_content_height(600)
            self.sw.set_min_content_width(380)
            # Force the scrollbar to occupy its own space (Non-overlay)
            self.sw.set_overlay_scrolling(False)
            self.calendar.add_page(
                PAGE_ID,
                ["audio-volume-high-symbolic"],
                tr("Audio"),
                self.sw,
                on_show=self._on_page_show,
                on_hide=self._on_page_hide,
            )

        # ------------------------------------------------------------- live
        def _on_page_show(self) -> None:
            self.update_ui()
            self._on_page_hide()
            self.watching = threading.Event()
            self.run_in_thread(self._watch, self.watching)

        def _on_page_hide(self) -> None:
            if self.watching is not None:
                self.watching.set()
                self.watching = None
            if self.sync_source:
                GLib.source_remove(self.sync_source)
                self.sync_source = 0

        def _watch(self, stop) -> None:
            """Worker thread: tells the GTK thread that something changed.

            Its connection is its own; ``self.pulse`` belongs to the GTK thread.
            """
            changed = []

            def on_event(_event):
                changed.append(True)
                raise pulsectl.PulseLoopStop

            while not stop.is_set():
                try:
                    with pulsectl.Pulse("jfshell-volume-page") as pulse:
                        pulse.event_mask_set("sink", "source", "sink_input", "server")
                        pulse.event_callback_set(on_event)
                        while not stop.is_set():
                            pulse.event_listen(timeout=0.5)
                            if changed:
                                changed.clear()
                                self.schedule_in_gtk_thread(self._request_sync)
                except Exception as e:
                    self.logger.error(f"Audio page lost PulseAudio: {e}")
                    stop.wait(2)

        def _request_sync(self, delay_ms: int = SYNC_DELAY_MS) -> None:
            if self.watching is not None and not self.sync_source:
                self.sync_source = GLib.timeout_add(delay_ms, self._sync)

        def _busy(self) -> bool:
            """Whether the user holds a slider, just moved one or has a list open."""
            return (
                time.monotonic() - self.touched < ECHO_SECONDS
                or any(menu.get_visible() for menu in self.menus)
                or any(
                    scale.get_state_flags() & Gtk.StateFlags.ACTIVE
                    for scale, _follow in self.controls.values()
                )
            )

        def _sync(self) -> bool:
            """Shows the current levels; the page is only rebuilt for other devices,
            applications or titles."""
            self.sync_source = 0
            if self._busy():
                self._request_sync(int(ECHO_SECONDS * 1000))
                return GLib.SOURCE_REMOVE
            try:
                audio = self._read_audio()
                if self._layout_of(audio) != self.layout_shown:
                    self.update_ui()
                else:
                    for key, objects in audio["levels"].items():
                        if key in self.controls:
                            self.controls[key][1](objects)
            except Exception as e:
                self.logger.error(f"Audio page sync failed: {e}")
            return GLib.SOURCE_REMOVE

        def _read_audio(self) -> dict:
            """Devices in use, applications, and what each slider stands for."""
            info = self.pulse.server_info()
            sink = self._lookup(self.pulse.get_sink_by_name, info.default_sink_name)
            source = self._lookup(
                self.pulse.get_source_by_name, info.default_source_name
            )
            # One row per application: an app can own several streams (e.g. Firefox)
            # and they are controlled together. Active streams come first so the
            # row shows what is actually playing.
            apps: dict[str, list] = {}
            for stream in self.pulse.sink_input_list():
                name = stream.proplist.get("application.name", "Unknown")
                apps.setdefault(name, []).append(stream)
            levels = {}
            if sink is not None:
                levels["output"] = [sink]
            if source is not None:
                levels["input"] = [source]
            for name, streams in apps.items():
                streams.sort(key=lambda st: bool(getattr(st, "corked", 0)))
                levels[f"app:{name}"] = streams
            return {
                "sink_name": info.default_sink_name,
                "source_name": info.default_source_name,
                "sink": sink,
                "source": source,
                "sinks": self.pulse.sink_list(),
                "sources": self.pulse.source_list(),
                "apps": apps,
                "levels": levels,
            }

        @staticmethod
        def _media_title(stream) -> str:
            return (
                stream.proplist.get("media.title")
                or stream.proplist.get("media.name")
                or ""
            )

        def _layout_of(self, audio: dict) -> tuple:
            """Everything on the page but the levels."""
            return (
                audio["sink_name"],
                audio["source_name"],
                tuple(device.index for device in audio["sinks"]),
                tuple(device.index for device in audio["sources"]),
                tuple(
                    (
                        name,
                        self._media_title(streams[0]),
                        tuple((stream.index, stream.sink) for stream in streams),
                    )
                    for name, streams in audio["apps"].items()
                ),
            )

        def _get_filtered_devices(self, is_mic=False):
            """Filters devices based on the user-defined blacklist."""
            devices = self.sc.all_microphones() if is_mic else self.sc.all_speakers()
            blacklist = self.mic_blacklist if is_mic else self.soundcard_blacklist
            return [d for d in devices if not any(b in d.name for b in blacklist)]

        def update_ui(self):
            """Rebuilds the UI structure and synchronizes current system devices."""
            root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            root_box.add_css_class("volume-page")
            root_box.set_margin_start(10)
            root_box.set_margin_end(10)
            root_box.set_margin_top(10)
            root_box.set_margin_bottom(10)

            audio = self._read_audio()
            self.layout_shown = self._layout_of(audio)
            self.controls = {}
            self.menus = []

            root_box.append(
                self._build_output_card(
                    self._get_filtered_devices(is_mic=False),
                    audio["sink"],
                    audio["sink_name"],
                )
            )
            root_box.append(
                self._build_input_card(
                    self._get_filtered_devices(is_mic=True),
                    audio["source"],
                    audio["source_name"],
                )
            )
            root_box.append(self._build_apps_card(audio))
            if self.sw:
                self.sw.set_child(root_box)

        def _lookup(self, getter, name):
            """Returns ``getter(name)`` or None when PulseAudio has no such object."""
            try:
                return getter(name)
            except pulsectl.PulseError:
                return None

        def _refresh_later(self) -> None:
            """Rebuild the page shortly after an action, once the popover has closed
            and asynchronous pactl commands had a moment to apply."""
            GLib.timeout_add(200, self._refresh_once)

        def _refresh_once(self) -> bool:
            try:
                self.update_ui()
            except Exception as e:
                self.logger.error(f"Audio page refresh failed: {e}")
            return GLib.SOURCE_REMOVE

        def _build_choice_button(
            self, face, choices: list, css_classes: list[str]
        ) -> Gtk.MenuButton:
            """Button that opens a popover list. ``face`` is an icon name or a widget.

            ``choices`` holds ``(label, checked, callback)`` tuples; ``None`` adds a
            separator.
            """
            btn = Gtk.MenuButton(css_classes=css_classes)
            if isinstance(face, str):
                btn.set_icon_name(face)
            else:
                btn.set_child(face)
            btn.set_valign(Gtk.Align.CENTER)

            popover = Gtk.Popover()
            popover.add_css_class("volume-device-popover")
            popover.set_has_arrow(False)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for choice in choices:
                if choice is None:
                    box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
                    continue
                label, checked, callback = choice
                item = Gtk.Button(css_classes=["volume-device-item"])
                item_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                check = Gtk.Image(icon_name="object-select-symbolic", pixel_size=14)
                check.add_css_class("volume-device-item-check")
                check.set_opacity(1.0 if checked else 0.0)
                item_row.append(check)
                item_row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
                item.set_child(item_row)
                item.connect("clicked", self._on_choice_clicked, popover, callback)
                box.append(item)
            popover.set_child(box)
            self.menus.append(popover)
            btn.set_popover(popover)
            return btn

        def _on_choice_clicked(self, _btn, popover, callback) -> None:
            popover.popdown()
            callback()

        def _device_choices(
            self, devices: list, audio_obj, current_name: str, is_mic: bool
        ) -> list:
            """The devices as ``(name, in use, callback)``.

            The one in use comes along even when the blacklist leaves it out.
            """
            command = "pactl set-default-source" if is_mic else "pactl set-default-sink"
            active = next((d for d in devices if d.id in (current_name or "")), None)
            choices = [
                (
                    d.name[: self.max_name_lenght],
                    d is active,
                    partial(self._set_default_device, command, d.id),
                )
                for d in devices
            ]
            if active is None and audio_obj is not None:
                name = audio_obj.description[: self.max_name_lenght]
                choices.insert(0, (name, True, lambda: None))
            return choices

        def _build_output_card(self, devices: list, sink, sink_name: str) -> Gtk.Box:
            """The volume in large, its slider and a button per output device."""
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for css in ("calendar-card", "calendar-today", "volume-output"):
                card.add_css_class(css)

            title = Gtk.Label(
                label=tr("Output"), xalign=0, css_classes=["volume-output-title"]
            )
            if sink is None:
                title.set_label(tr("No output device"))
                card.append(title)
            else:
                scale, value, mute = self.create_volume_controls("output", [sink])
                value.add_css_class("volume-output-value")
                mute.set_valign(Gtk.Align.START)
                mute.set_halign(Gtk.Align.END)
                mute.set_hexpand(True)
                texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                texts.append(title)
                texts.append(value)
                head = Gtk.Box()
                head.append(texts)
                head.append(mute)
                card.append(head)
                card.append(scale)

            choices = self._device_choices(devices, sink, sink_name, is_mic=False)
            chips = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            chips.add_css_class("volume-chips")
            names = [name for name, _active, _callback in choices]
            for row in chip_rows(names, CHIP_CHARS, CHIP_ROW_CHARS):
                line = Gtk.Box(spacing=6)
                for index in row:
                    line.append(self._build_chip(*choices[index]))
                chips.append(line)
            card.append(chips)
            return card

        def _build_chip(self, name: str, active: bool, callback) -> Gtk.Button:
            label = Gtk.Label(label=name)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(CHIP_CHARS)
            chip = Gtk.Button(child=label, css_classes=["volume-chip"])
            chip.set_tooltip_text(name)
            if active:
                chip.add_css_class("active")
            else:
                chip.connect("clicked", lambda _b: callback())
            return chip

        def _build_input_card(self, devices: list, source, source_name: str) -> Gtk.Box:
            """The microphone in one line; its name opens the list of devices."""
            card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            card.add_css_class("calendar-card")
            card.add_css_class("volume-input")
            if source is None:
                card.append(Gtk.Label(label=tr("No input device"), xalign=0))
                return card

            choices = self._device_choices(devices, source, source_name, is_mic=True)
            name = Gtk.Label(label=next(c[0] for c in choices if c[1]), xalign=0)
            name.set_ellipsize(Pango.EllipsizeMode.END)
            name.add_css_class("volume-name")
            face = Gtk.Box(spacing=4)
            face.append(name)
            face.append(Gtk.Image(icon_name="pan-down-symbolic", pixel_size=14))
            picker = self._build_choice_button(face, choices, ["volume-device-picker"])
            picker.set_halign(Gtk.Align.START)
            picker.set_hexpand(True)

            scale, value, mute = self.create_volume_controls(
                "input", [source], is_mic=True
            )
            top = Gtk.Box(spacing=8)
            top.append(picker)
            top.append(value)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            body.append(top)
            body.append(scale)
            card.append(mute)
            card.append(body)
            return card

        def _set_default_device(self, cmd: str, device_id: str) -> None:
            self.run_cmd(f"{cmd} {device_id}")
            self._refresh_later()

        def _build_apps_card(self, audio: dict) -> Gtk.Box:
            """Card listing every playback stream as one compact row."""
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            card.add_css_class("calendar-card")
            card.add_css_class("volume-apps")
            card.set_vexpand(True)

            sinks, grouped_apps = audio["sinks"], audio["apps"]
            default_idx = audio["sink"].index if audio["sink"] is not None else None
            hidden = sum(name in self.ignored_streams for name in grouped_apps)
            if len(grouped_apps) == hidden and not self.show_ignored:
                card.append(
                    Gtk.Label(
                        label=tr("No applications playing audio"),
                        css_classes=["volume-empty"],
                        vexpand=True,
                    )
                )
            for app_name, streams in grouped_apps.items():
                is_ignored = app_name in self.ignored_streams
                if is_ignored and not self.show_ignored:
                    continue
                card.append(
                    self._build_app_row(
                        streams, app_name, is_ignored, sinks, default_idx
                    )
                )
            if hidden:
                face = Gtk.Box(spacing=6)
                face.append(
                    Gtk.Image(
                        icon_name="view-visible-symbolic"
                        if self.show_ignored
                        else "view-conceal-symbolic",
                        pixel_size=16,
                    )
                )
                face.append(Gtk.Label(label=hidden_text(hidden, self.show_ignored)))
                toggle = Gtk.Button(child=face, css_classes=["volume-hidden"])
                toggle.set_halign(Gtk.Align.START)
                toggle.connect("clicked", self._on_toggle_ignored)
                card.append(toggle)
            return card

        def _build_app_row(
            self, streams: list, app_name: str, is_ignored: bool, sinks: list, default_idx
        ) -> Gtk.Box:
            """One application: icon, name and title, slider, output picker, mute."""
            stream = streams[0]
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class("volume-app")
            if is_ignored:
                row.add_css_class("ignored")

            icon_lookup = app_name.lower().replace(" ", "-")
            app_icon = Gtk.Image(pixel_size=32)
            app_icon.set_from_icon_name(self.icon_exist(icon_lookup))
            app_icon.set_valign(Gtk.Align.CENTER)

            media_title = self._media_title(stream)
            scale, percent_lbl, mute_btn = self.create_volume_controls(
                f"app:{app_name}", streams, is_stream=True
            )

            name_lbl = Gtk.Label(
                label=app_name, xalign=0, hexpand=True, css_classes=["volume-name"]
            )
            name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            top.append(name_lbl)
            top.append(percent_lbl)

            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            body.set_hexpand(True)
            body.append(top)
            if media_title and media_title != app_name:
                title_lbl = Gtk.Label(
                    label=media_title, xalign=0, css_classes=["volume-app-title"]
                )
                title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                title_lbl.set_tooltip_text(media_title)
                body.append(title_lbl)
            body.append(scale)

            route_btn = self.create_sink_selector(
                streams, sinks, default_idx, app_name, is_ignored
            )
            route_btn.set_tooltip_text(tr("Output device"))

            row.append(app_icon)
            row.append(body)
            row.append(route_btn)
            row.append(mute_btn)
            return row

        def _on_toggle_ignored(self, _):
            self.show_ignored = not self.show_ignored
            self.update_ui()

        def _toggle_ignored_app(self, app_name: str) -> None:
            if app_name in self.ignored_streams:
                self.ignored_streams.remove(app_name)
            else:
                self.ignored_streams.append(app_name)
            self.set_plugin_setting(["ignored_streams"], self.ignored_streams)
            self._refresh_later()

        def create_volume_controls(
            self,
            key: str,
            audio_objs: list,
            is_stream: bool = False,
            is_mic: bool = False,
        ):
            """Returns ``(scale, percent_label, mute_button)`` bound to ``audio_objs``.

            Every object in the list is changed together; the first one provides the
            state. ``key`` is what ``_read_audio`` calls them, to follow changes made
            elsewhere.
            """
            audio_objs = list(audio_objs)
            icon_on, icon_off = (
                ("audio-input-microphone-symbolic", "microphone-disabled-symbolic")
                if is_mic
                else ("audio-volume-high-symbolic", "audio-volume-muted-symbolic")
            )
            muted = [all(bool(o.mute) for o in audio_objs)]
            percent = round(audio_objs[0].volume.value_flat * 100)
            following = [False]

            percent_lbl = Gtk.Label(xalign=0, css_classes=["volume-percent"])
            adj = Gtk.Adjustment(
                value=percent, lower=0, upper=MAX_PERCENT, step_increment=1
            )
            scale = Gtk.Scale(
                orientation=Gtk.Orientation.HORIZONTAL,
                adjustment=adj,
                hexpand=True,
                draw_value=False,
            )
            scale.add_css_class("volume-scale")
            # A drag also catches on a mark.
            scale.add_mark(100, Gtk.PositionType.BOTTOM, None)
            mute_btn = Gtk.Button(css_classes=["volume-mute"])
            mute_btn.set_valign(Gtk.Align.CENTER)
            boost = [""]

            def show_mute():
                mute_btn.set_icon_name(icon_off if muted[0] else icon_on)
                mute_btn.set_tooltip_text(tr("Unmute") if muted[0] else tr("Mute"))
                for widget in (scale, percent_lbl):
                    if muted[0]:
                        widget.add_css_class("muted")
                    else:
                        widget.remove_css_class("muted")

            def show_level(level):
                percent_lbl.set_label(f"{level}%")
                if boost[0]:
                    scale.remove_css_class(boost[0])
                boost[0] = "" if muted[0] else boost_class(min(level, MAX_PERCENT))
                if boost[0]:
                    scale.add_css_class(boost[0])

            def on_mute_clicked(_btn):
                muted[0] = not muted[0]
                for obj in audio_objs:
                    self.pulse.mute(obj, muted[0])
                show_mute()
                show_level(round(adj.get_value()))

            def on_val_changed(_scale):
                level = round(adj.get_value())
                show_level(level)
                if following[0]:
                    return
                self.touched = time.monotonic()
                for obj in audio_objs:
                    if is_stream:
                        self.pulse.sink_input_volume_set(
                            obj.index,
                            pulsectl.PulseVolumeInfo(
                                level / 100, len(obj.volume.values)
                            ),
                        )
                    else:
                        self.pulse.volume_set_all_chans(obj, level / 100)

            def follow(objects):
                """Shows levels set by someone else, without setting them again."""
                audio_objs[:] = objects
                was_muted, muted[0] = muted[0], all(bool(o.mute) for o in objects)
                if muted[0] != was_muted:
                    show_mute()
                level = round(objects[0].volume.value_flat * 100)
                following[0] = True
                try:
                    if round(adj.get_value()) != min(level, MAX_PERCENT):
                        adj.set_value(level)
                finally:
                    following[0] = False
                show_level(level)

            self.controls[key] = (scale, follow)
            show_mute()
            show_level(percent)
            mute_btn.connect("clicked", on_mute_clicked)
            scale.connect("value-changed", on_val_changed)
            return scale, percent_lbl, mute_btn

        def create_sink_selector(
            self, streams: list, sinks: list, default_idx, app_name: str, is_ignored: bool
        ) -> Gtk.MenuButton:
            """Headphones button whose popover lists the output devices for an app."""
            stream_indexes = [st.index for st in streams]
            on_default = default_idx is not None and all(
                st.sink == default_idx for st in streams
            )
            choices = []
            if default_idx is not None:
                choices.append(
                    (
                        tr("Default device"),
                        on_default,
                        partial(self._move_streams, stream_indexes, default_idx),
                    )
                )
                choices.append(None)
            for s in sinks:
                choices.append(
                    (
                        s.description,
                        all(st.sink == s.index for st in streams) and not on_default,
                        partial(self._move_streams, stream_indexes, s.index),
                    )
                )
            choices.append(None)
            choices.append(
                (
                    tr("Show application") if is_ignored else tr("Hide application"),
                    False,
                    partial(self._toggle_ignored_app, app_name),
                )
            )
            return self._build_choice_button(
                "audio-headphones-symbolic", choices, ["volume-app-route"]
            )

        def _move_streams(self, stream_indexes: list[int], sink_index: int) -> None:
            for index in stream_indexes:
                self.pulse.sink_input_move(index, sink_index)
            self._refresh_later()

        def on_disable(self):
            self._on_page_hide()
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)
            Gtk.StyleContext.remove_provider_for_display(
                Gdk.Display.get_default(), self.boost_provider
            )
            if self.pulse:
                self.pulse.close()

    return AdvancedVolumePlugin