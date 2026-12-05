def get_plugin_metadata(panel):
    id = "org.jfshell.plugin.screen_recorder"
    description = (
        "Systray button that records the whole desktop, one monitor, one window "
        "or a region selected with slurp to a video file on the GPU. Needs the jff-desktop-encode helper: when it is not in PATH the "
        "button offers to build it from the source that comes with the plugin."
    )
    container, id = panel.config_handler.get_plugin_container("top-panel-systray", id)
    # Starts in the overflow revealer. The setting stays in the config, so it can be turned off.
    if panel.config_handler.get_root_setting([id, "hide_in_systray"]) is None:
        panel.config_handler.set_root_setting([id, "hide_in_systray"], True)
    return {
        "id": id,
        "name": "Screen Recorder",
        "version": "1.0.0",
        "enabled": True,
        "deps": ["top_panel"],
        "container": container,
        "description": description,
    }


def get_plugin_class():
    import os
    import threading
    from dataclasses import replace
    from datetime import datetime

    from src.plugins.core._base import BasePlugin
    from ._audio import NO_AUDIO, default_audio, list_audio_choices
    from ._build import (
        INSTALL_HINT,
        build_encoder,
        missing_requirements,
        restart_command,
    )
    from ._recording import (
        RecorderError,
        RecordingSettings,
        build_settings,
        data_home,
        find_helper,
        output_names,
        output_path,
    )
    from ._region import find_slurp, select_region
    from ._session import DesktopRecorder
    from ._windows import NO_WINDOW, build_window_choices

    ICON_IDLE = "media-record-symbolic"
    ICON_RECORDING = "media-playback-stop-symbolic"
    ICON_SETUP = "dialog-warning-symbolic"
    TIP_IDLE = "Start screen recording"
    TIP_RECORDING = "Stop screen recording"
    TIP_SETUP = "Screen recording needs its encoder, click to build it"
    ALL_OUTPUTS = "All outputs"

    class ScreenRecorderPlugin(BasePlugin):
        """Toggle button that records every monitor, one monitor, a window or a region to a video file."""

        def on_start(self):
            """Create the systray button and register the settings."""
            self.recording = False
            self.stop_event = None
            self.selected_output = None
            self.selected_audio = None
            self.audio_remembered = False
            self.audio_default = ""
            self.audio_choices = [(NO_AUDIO, None)]
            self.window_choices = [(NO_WINDOW, None)]
            self.popover = None
            self.building = False
            self.selecting = False
            self.needs_build = find_helper() is None
            self.btn = self.gtk.Button()
            self.btn.add_css_class("panel-button")
            self.btn.add_css_class("screen-recorder-button")
            self.btn.set_icon_name(ICON_SETUP if self.needs_build else ICON_IDLE)
            self.btn.set_tooltip_text(TIP_SETUP if self.needs_build else TIP_IDLE)
            self.btn.connect("clicked", self.on_clicked)
            self.add_cursor_effect(self.btn)
            self.main_widget = (self.btn, "append")
            try:
                self.read_settings()
            except RecorderError:
                # Without the encoder the settings are only read to register their hints.
                if not self.needs_build:
                    raise
            if self.needs_build:
                self.logger.warning(
                    "Screen recorder: jff-desktop-encode is not installed, "
                    "the button offers to build it."
                )
                self.build_setup_popover()
            else:
                self.build_popover()

        def build_setup_popover(self) -> None:
            """The popover that asks to build the encoder, and later to reload the panel."""
            text = (
                "Recording needs the GPU encoder, jff-desktop-encode, and it is not "
                "installed. It can be built from the source that comes with this "
                "plugin. That needs a C compiler, make, pkg-config and the ffmpeg "
                "development files. Nothing is installed system-wide: the program "
                f"goes to {data_home()}/bin."
            )
            self.setup_status = self.gtk.Label(
                label="", xalign=0, wrap=True, max_width_chars=48, selectable=True
            )
            self.build_button = self.gtk.Button(label="Build the encoder")
            self.build_button.add_css_class("suggested-action")
            self.build_button.connect("clicked", self.on_build_clicked)
            self.reload_button = self.gtk.Button(label="Reload the panel")
            self.reload_button.add_css_class("suggested-action")
            self.reload_button.connect("clicked", self.on_reload_clicked)
            self.reload_button.set_visible(False)
            box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 8)
            for margin in ("top", "bottom", "start", "end"):
                getattr(box, f"set_margin_{margin}")(12)
            box.append(
                self.gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=48)
            )
            box.append(self.setup_status)
            box.append(self.build_button)
            box.append(self.reload_button)
            self.popover = self.gtk.Popover()
            self.popover.set_child(box)
            self.popover.set_parent(self.btn)

        def on_build_clicked(self, *_) -> None:
            """The user agreed: build the encoder on a worker thread."""
            if self.building:
                return
            self.building = True
            self.build_button.set_sensitive(False)
            self.setup_status.set_label("Building, this takes a little while...")
            self.run_in_thread(self.build_helper)

        def build_helper(self) -> None:
            """Worker thread: check the tools, build, then report on the GTK thread."""
            path = None
            error = None
            try:
                missing = missing_requirements()
                if missing:
                    raise RecorderError(
                        "Missing: " + "; ".join(missing) + ".\n" + INSTALL_HINT
                    )
                path = build_encoder()
            except RecorderError as err:
                error = str(err)
            except Exception as err:
                self.logger.exception("Screen recorder build crashed")
                error = str(err)
            self.schedule_in_gtk_thread(self.build_finished, path, error)

        def build_finished(self, path, error) -> None:
            """Show how the build went: a retry, or the button that reloads the panel."""
            self.building = False
            if self.popover is None:
                return
            if error:
                self.logger.error(f"Screen recorder build: {error}")
                self.setup_status.set_label(error)
                self.build_button.set_label("Try again")
                self.build_button.set_sensitive(True)
                return
            self.logger.info(f"Screen recorder: built {path}")
            self.setup_status.set_label(
                "The encoder is built. Reload the panel to start recording."
            )
            self.build_button.set_visible(False)
            self.reload_button.set_visible(True)
            self.btn.set_tooltip_text("Reload the panel to start recording")

        def on_reload_clicked(self, *_) -> None:
            """Start the panel again, which also loads the plugin with the encoder."""
            self.popover.popdown()
            command = restart_command(
                self.path_handler.get_root_path(), os.path.exists("/.flatpak-info")
            )
            try:
                self.run_cmd(command)
            except Exception as err:
                self.logger.error(f"Screen recorder: panel reload failed: {err}")
                self.notify_send(
                    "Screen recorder",
                    f"Could not reload the panel: {err}",
                    "dialog-error",
                )

        def build_popover(self) -> None:
            """The popover that picks what to record: every output or one, a window, and the audio."""
            self.choices = self.gtk.StringList.new([ALL_OUTPUTS])
            self.dropdown = self.gtk.DropDown.new(self.choices, None)
            self.window_names = self.gtk.StringList.new([NO_WINDOW])
            self.window_dropdown = self.gtk.DropDown.new(self.window_names, None)
            self.audio_names = self.gtk.StringList.new([NO_AUDIO])
            self.audio_dropdown = self.gtk.DropDown.new(self.audio_names, None)
            start = self.gtk.Button(label="Start recording")
            start.add_css_class("suggested-action")
            start.connect("clicked", self.on_start_clicked)
            region = self.gtk.Button(label="Record a region")
            region.connect("clicked", self.on_region_clicked)
            if find_slurp() is None:
                region.set_sensitive(False)
                region.set_tooltip_text("Install slurp to select a region")
            box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 8)
            for margin in ("top", "bottom", "start", "end"):
                getattr(box, f"set_margin_{margin}")(12)
            box.append(self.gtk.Label(label="Record", xalign=0))
            box.append(self.dropdown)
            box.append(self.gtk.Label(label="Window", xalign=0))
            box.append(self.window_dropdown)
            box.append(self.gtk.Label(label="Audio", xalign=0))
            box.append(self.audio_dropdown)
            box.append(start)
            box.append(region)
            self.popover = self.gtk.Popover()
            self.popover.set_child(box)
            self.popover.set_parent(self.btn)

        def fetch_outputs(self) -> None:
            """Worker thread: ask jff for the monitors and the windows and the sound
            server for the audio sources, then open the popover."""
            try:
                names = output_names(self.ipc.list_outputs())
            except Exception as err:
                self.logger.error(f"Screen recorder could not list outputs: {err}")
                names = []
            try:
                windows = build_window_choices(self.ipc.list_windows())
            except Exception as err:
                self.logger.error(f"Screen recorder could not list windows: {err}")
                windows = [(NO_WINDOW, None)]
            try:
                audio = list_audio_choices()
            except Exception as err:
                self.logger.error(
                    f"Screen recorder could not list audio sources: {err}"
                )
                audio = [(NO_AUDIO, None)]
            self.schedule_in_gtk_thread(self.show_popover, names, audio, windows)

        def show_popover(self, names, audio, windows=None) -> None:
            """Fill the dropdowns and open the popover (GTK thread).

            The window dropdown always starts on None: a window is not remembered.
            """
            if self.recording or self.selecting:
                return
            self.choices.splice(0, self.choices.get_n_items(), [ALL_OUTPUTS] + names)
            index = (
                names.index(self.selected_output) + 1
                if (self.selected_output in names)
                else 0
            )
            self.dropdown.set_selected(index)
            self.window_choices = windows or [(NO_WINDOW, None)]
            self.window_names.splice(
                0,
                self.window_names.get_n_items(),
                [label for label, _ in self.window_choices],
            )
            self.window_dropdown.set_selected(0)
            self.audio_choices = audio
            self.audio_names.splice(
                0, self.audio_names.get_n_items(), [label for label, _ in audio]
            )
            wanted = (
                self.selected_audio
                if self.audio_remembered
                else default_audio(self.audio_default, audio)
            )
            self.audio_dropdown.set_selected(
                next((i for i, (_, name) in enumerate(audio) if name == wanted), 0)
            )
            self.popover.popup()

        def on_start_clicked(self, *_) -> None:
            """Start recording what the dropdowns show (a chosen window wins over the monitor)."""
            chosen = self.dropdown.get_selected()
            self.selected_output = (
                None if chosen == 0 else self.choices.get_string(chosen)
            )
            self.remember_audio()
            picked = self.window_dropdown.get_selected()
            window = (
                self.window_choices[picked][1]
                if picked < len(self.window_choices)
                else None
            )
            self.popover.popdown()
            self.start_recording(self.selected_output, self.selected_audio, window)

        def remember_audio(self) -> None:
            """Keep the audio source the dropdown shows for this and the next recording."""
            index = self.audio_dropdown.get_selected()
            self.selected_audio = (
                self.audio_choices[index][1]
                if index < len(self.audio_choices)
                else None
            )
            self.audio_remembered = True

        def on_region_clicked(self, *_) -> None:
            """Select a region with slurp, then record it (the dropdowns above Audio are not used)."""
            if self.recording or self.selecting:
                return
            self.remember_audio()
            self.popover.popdown()
            self.selecting = True
            self.run_in_thread(self.pick_region)

        def pick_region(self) -> None:
            """Worker thread: run slurp and ask jff how big the selected monitor is."""
            region = None
            error = None
            try:
                slurp = find_slurp()
                if slurp is None:
                    raise RecorderError("slurp is not installed")
                region = select_region(slurp)
                if region is not None:
                    outputs = self.ipc.list_outputs() or []
                    geometry = next(
                        (
                            o["geometry"]
                            for o in outputs
                            if o.get("name") == region.output
                        ),
                        None,
                    )
                    if geometry is None:
                        raise RecorderError(f"jff reports no monitor {region.output}")
                    region = replace(
                        region,
                        output_width=int(geometry["width"]),
                        output_height=int(geometry["height"]),
                    )
            except RecorderError as err:
                error = str(err)
            except Exception as err:
                self.logger.exception("Screen recorder region selection crashed")
                error = str(err)
            self.schedule_in_gtk_thread(self.region_picked, region, error)

        def region_picked(self, region, error) -> None:
            """Start recording the selection, unless it was cancelled (GTK thread)."""
            self.selecting = False
            if self.popover is None:
                return
            if error:
                self.notify_send("Screen recorder", error, "dialog-error")
            elif region is not None:
                self.start_recording(region.output, self.selected_audio, region=region)

        def videos_dir(self) -> str:
            """The user's Videos folder, the home folder when there is none."""
            path = self.glib.get_user_special_dir(
                self.glib.UserDirectory.DIRECTORY_VIDEOS
            )
            return path or os.path.expanduser("~")

        def read_settings(
            self, output=None, audio=None, window=None
        ) -> RecordingSettings:
            """Read the settings for a new recording.

            Args:
                output: Name of the one monitor to record, None for every monitor.
                audio: Name of the audio source to record, None for no audio.
                window: Id of the one window to record, None for no window.

            Returns:
                The settings, with the file named after the current time.

            Raises:
                RecorderError: The helper is gone or a setting is not usable.
            """
            out_dir = self.get_plugin_setting_add_hint(
                ["output_dir"],
                "",
                "Folder for the recordings. Empty: the Videos folder.",
            )
            fps = self.get_plugin_setting_add_hint(
                ["fps"], 30, "Frame rate of the video file."
            )
            crf = self.get_plugin_setting_add_hint(
                ["crf"], 23, "Quality (VAAPI quantizer), lower is better."
            )
            cursor = self.get_plugin_setting_add_hint(
                ["cursor"], False, "Paint the pointer into the video."
            )
            linear = self.get_plugin_setting_add_hint(
                ["linear"],
                False,
                "Use linear buffers only, for a GPU that can't import tiled ones.",
            )
            codec = self.get_plugin_setting_add_hint(
                ["codec"],
                "",
                "VAAPI encoder, for example hevc_vaapi or av1_vaapi. "
                "Empty: h264_vaapi, or hevc_vaapi above 4096 pixels.",
            )
            self.audio_default = self.get_plugin_setting_add_hint(
                ["audio"],
                "",
                "Audio the popover starts with: empty for none, desktop (the sound "
                "of the default output), mic (the default input) or a source name "
                "from pactl list sources short.",
            )
            encoder = find_helper()
            if encoder is None:
                raise RecorderError("jff-desktop-encode is not installed")
            folder = os.path.expanduser(out_dir) if out_dir else self.videos_dir()
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as err:
                raise RecorderError(f"can't use {folder}: {err}") from None
            return build_settings(
                encoder,
                output_path(folder, datetime.now()),
                fps,
                crf,
                cursor,
                linear,
                codec,
                output,
                audio,
                window,
            )

        def on_clicked(self, *_):
            """Ask the running recording to stop, or open the popover to start one or to build the encoder."""
            if self.needs_build:
                self.popover.popup()
                return
            if self.selecting:
                return
            if self.recording:
                self.btn.set_sensitive(False)
                self.stop_event.set()
                return
            self.run_in_thread(self.fetch_outputs)

        def start_recording(self, output, audio=None, window=None, region=None) -> None:
            """Start a recording of one monitor, or of every monitor when None.

            The sound of ``audio`` goes into the file too, when it is not None.
            With a ``window`` id that window is recorded instead of the monitors.
            With a ``region`` only that part of the monitor ``output`` is recorded.
            """
            try:
                settings = self.read_settings(output, audio, window)
            except RecorderError as err:
                self.notify_send("Screen recorder", str(err), "dialog-error")
                return
            self.stop_event = threading.Event()
            self.recording = True
            self.btn.set_icon_name(ICON_RECORDING)
            self.btn.set_tooltip_text(TIP_RECORDING)
            self.btn.add_css_class("recording")
            self.run_in_thread(self.record, settings, self.stop_event, region)

        def record(self, settings: RecordingSettings, stop_event, region=None) -> None:
            """Worker thread: record until stopped, then report on the GTK thread."""
            files = []
            error = None
            try:
                recorder = DesktopRecorder(settings, self.logger, region)
                files = recorder.run(stop_event)
            except RecorderError as err:
                error = str(err)
            except Exception as err:
                self.logger.exception("Screen recorder crashed")
                error = str(err)
            self.schedule_in_gtk_thread(self.finished, files, error)

        def finished(self, files, error) -> None:
            """Back to the idle button and tell the user how it went (GTK thread)."""
            self.recording = False
            self.stop_event = None
            self.btn.set_sensitive(True)
            self.btn.set_icon_name(ICON_IDLE)
            self.btn.set_tooltip_text(TIP_IDLE)
            self.btn.remove_css_class("recording")
            if error:
                self.notify_send("Recording failed", error, "dialog-error")
            elif files:
                self.notify_send("Recording saved", "\n".join(files), "media-record")

        def on_disable(self) -> None:
            """Stop a running recording so its file is closed properly."""
            if self.popover is not None:
                self.popover.unparent()
                self.popover = None
            if self.stop_event is not None:
                self.stop_event.set()

    return ScreenRecorderPlugin
