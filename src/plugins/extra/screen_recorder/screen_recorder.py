def get_plugin_metadata(panel):
    id = "org.jfshell.plugin.screen_recorder"
    description = (
        "Systray button that records the whole desktop, one monitor, one window "
        "or a region selected with slurp to a video file on the GPU. The plugin "
        "build step for its jff-desktop-encode helper runs automatically."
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
        "deps": ["top_panel", "css_generator"],
        "container": container,
        "description": description,
    }


def get_plugin_class():
    import os
    import threading
    from dataclasses import replace
    from datetime import datetime

    from gi.repository import Pango
    from src.plugins.core._base import BasePlugin
    from ._app_audio import APP_PREFIX, AppCapture, list_app_choices, window_audio
    from ._audio import NO_AUDIO, default_audio, list_audio_choices
    from ._build import (
        INSTALL_HINT,
        build_encoder,
        current_helper,
        missing_requirements,
        usable_helper,
    )
    from ._recording import (
        RecorderError,
        RecordingSettings,
        build_settings,
        data_home,
        output_names,
        output_path,
    )
    from ._region import find_slurp, select_region
    from ._saved import TITLE as SAVED_TITLE
    from ._saved import SavedNotifier, body as saved_body
    from ._session import DesktopRecorder
    from ._windows import build_window_choices

    ICON_IDLE = "media-record-symbolic"
    ICON_RECORDING = "media-playback-stop-symbolic"
    ICON_SETUP = "dialog-warning-symbolic"
    TIP_IDLE = "Start screen recording"
    TIP_RECORDING = "Stop screen recording"
    TIP_SETUP = "Building the screen recording encoder"
    TIP_FAILED = "The screen recording encoder could not be built"
    ALL_OUTPUTS = "All monitors"
    NO_WINDOWS = "No open windows"
    MODE_SCREEN, MODE_WINDOW, MODE_REGION = "screen", "window", "region"
    MODES = (
        (MODE_SCREEN, "Screen", "video-display-symbolic"),
        (MODE_WINDOW, "Window", "focus-windows-symbolic"),
        (MODE_REGION, "Region", "edit-select-all-symbolic"),
    )
    START_LABELS = {
        MODE_SCREEN: "Start recording",
        MODE_WINDOW: "Record window",
        MODE_REGION: "Select region and record",
    }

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
            self.window_choices = []
            self.window_pids = {}
            self.audio_timer = False
            self.reading_audio = False
            self.saved = SavedNotifier(self.logger)
            self.mode = MODE_SCREEN
            self.popover = None
            self.building = False
            self.selecting = False
            self.needs_build = current_helper() is None
            self.btn = self.gtk.Button()
            self.btn.add_css_class("panel-button")
            self.btn.add_css_class("screen-recorder-button")
            self.btn.set_icon_name(ICON_SETUP if self.needs_build else ICON_IDLE)
            self.btn.set_tooltip_text(TIP_SETUP if self.needs_build else TIP_IDLE)
            self.btn.connect("clicked", self.on_clicked)
            self.add_cursor_effect(self.btn)
            self.main_widget = (self.btn, "append")
            self.plugins["css_generator"].install_css("screen_recorder.css")
            try:
                self.read_settings()
            except RecorderError:
                # Without the encoder the settings are only read to register their hints.
                if not self.needs_build:
                    raise
            if self.needs_build:
                self.logger.info("Screen recorder: building jff-desktop-encode")
                self.build_setup_popover()
                self.on_build_clicked()
            else:
                self.build_popover()

        def build_setup_popover(self) -> None:
            """The popover shown while the encoder is built, with a retry if that fails."""
            text = (
                "Recording needs the GPU encoder, jff-desktop-encode. It is built from "
                "the source that comes with this plugin, which needs a C compiler, "
                "make, pkg-config and the ffmpeg development files. Nothing is "
                f"installed system-wide: the program goes to {data_home()}/bin."
            )
            self.setup_status = self.gtk.Label(
                label="", xalign=0, wrap=True, max_width_chars=36, selectable=True
            )
            self.build_button = self.gtk.Button(label="Try again")
            self.build_button.add_css_class("suggested-action")
            self.build_button.connect("clicked", self.on_build_clicked)
            box = self.popover_box()
            box.append(
                self.gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=36)
            )
            box.append(self.setup_status)
            box.append(self.build_button)
            self.attach_popover(box)

        def on_build_clicked(self, *_) -> None:
            """Build the encoder on a worker thread."""
            if self.building:
                return
            self.building = True
            self.build_button.set_sensitive(False)
            self.setup_status.set_label("Building, this takes a little while...")
            self.btn.set_tooltip_text(TIP_SETUP)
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
            """Get ready to record, or show why the build failed (GTK thread).

            A failed build still leaves recording possible when an older helper exists.
            """
            self.building = False
            if self.popover is None:
                return
            if error:
                self.logger.error(f"Screen recorder build: {error}")
                if usable_helper() is None:
                    self.setup_status.set_label(error)
                    self.build_button.set_sensitive(True)
                    self.btn.set_tooltip_text(TIP_FAILED)
                    return
                self.notify_send(
                    "Screen recorder",
                    f"Could not update the encoder, using the old one.\n{error}",
                    "dialog-warning",
                )
            else:
                self.logger.info(f"Screen recorder: built {path}")
            self.needs_build = False
            self.popover.unparent()
            self.build_popover()
            self.btn.set_icon_name(ICON_IDLE)
            self.btn.set_tooltip_text(TIP_IDLE)
            try:
                self.read_settings()
            except RecorderError as err:
                self.logger.error(f"Screen recorder: {err}")

        def popover_box(self):
            """The column every popover of the plugin is made of, with its title."""
            box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 14)
            box.add_css_class("screen-recorder-popover")
            box.set_size_request(300, -1)
            header = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 8)
            header.append(self.gtk.Image.new_from_icon_name(ICON_IDLE))
            title = self.gtk.Label(label="Screen recorder", xalign=0)
            title.add_css_class("screen-recorder-title")
            header.append(title)
            box.append(header)
            return box

        def attach_popover(self, box) -> None:
            """Put ``box`` in a popover of the panel button."""
            self.popover = self.gtk.Popover()
            self.popover.set_child(box)
            self.popover.set_parent(self.btn)
            # The button's tooltip would cover the popover.
            self.popover.connect("notify::visible", self.on_popover_visible)

        def on_popover_visible(self, popover, _) -> None:
            """Hide the button's tooltip and keep the audio list fresh while open."""
            visible = popover.get_visible()
            self.btn.set_has_tooltip(not visible)
            if visible and not self.needs_build and not self.audio_timer:
                self.audio_timer = True
                self.glib.timeout_add_seconds(1, self.refresh_audio)

        def refresh_audio(self) -> bool:
            """Timer (GTK thread): read the audio sources again while the popover is open."""
            if self.popover is None or not self.popover.get_visible():
                self.audio_timer = False
                return False
            if not self.reading_audio:
                self.reading_audio = True
                self.run_in_thread(self.reread_audio)
            return True

        def reread_audio(self) -> None:
            """Worker thread: list the audio sources, then update the dropdown."""
            audio = None
            try:
                audio = self.read_audio_choices()
            finally:
                self.schedule_in_gtk_thread(self.audio_reread, audio)

        def audio_reread(self, audio) -> None:
            """Show a changed list, keeping the selection if it is still there (GTK thread)."""
            self.reading_audio = False
            if audio is None or self.popover is None or audio == self.audio_choices:
                return
            picked = self.audio_dropdown.get_selected()
            current = (
                self.audio_choices[picked][1]
                if picked < len(self.audio_choices)
                else None
            )
            self.fill_audio(audio, current)

        def read_audio_choices(self):
            """Every audio entry: the devices and the applications that play now."""
            try:
                audio = list_audio_choices()
            except Exception as err:
                self.logger.error(
                    f"Screen recorder could not list audio sources: {err}"
                )
                audio = [(NO_AUDIO, None)]
            try:
                audio = audio + list_app_choices()
            except Exception as err:
                self.logger.error(f"Screen recorder could not list applications: {err}")
            return audio

        def fill_audio(self, audio, wanted) -> None:
            """Put ``audio`` in the dropdown and select ``wanted``, else no audio."""
            self.audio_choices = audio
            self.audio_names.splice(
                0, self.audio_names.get_n_items(), [label for label, _ in audio]
            )
            self.audio_dropdown.set_selected(
                next((i for i, (_, name) in enumerate(audio) if name == wanted), 0)
            )

        def make_dropdown(self, model):
            """A dropdown that shortens long names, so a window title can't widen the popover."""

            def setup(_, item):
                item.set_child(
                    self.gtk.Label(
                        xalign=0,
                        ellipsize=Pango.EllipsizeMode.END,
                        max_width_chars=28,
                    )
                )

            def bind(_, item):
                text = item.get_item().get_string()
                item.get_child().set_label(text)
                item.get_child().set_tooltip_text(text)

            factory = self.gtk.SignalListItemFactory()
            factory.connect("setup", setup)
            factory.connect("bind", bind)
            dropdown = self.gtk.DropDown.new(model, None)
            dropdown.set_factory(factory)
            dropdown.set_hexpand(True)
            return dropdown

        def make_field(self, title: str, widget):
            """A small heading over a control."""
            field = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
            label = self.gtk.Label(label=title, xalign=0)
            label.add_css_class("screen-recorder-heading")
            field.append(label)
            field.append(widget)
            return field

        def make_mode_switcher(self):
            """The row of buttons that picks what to record."""
            row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            row.set_homogeneous(True)
            self.mode_buttons = {}
            first = None
            for mode, title, icon in MODES:
                content = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
                image = self.gtk.Image.new_from_icon_name(icon)
                image.set_pixel_size(22)
                content.append(image)
                content.append(self.gtk.Label(label=title))
                button = self.gtk.ToggleButton()
                button.set_child(content)
                button.add_css_class("screen-recorder-mode")
                if first is None:
                    first = button
                else:
                    button.set_group(first)
                button.connect("toggled", self.on_mode_toggled, mode)
                self.add_cursor_effect(button)
                self.mode_buttons[mode] = button
                row.append(button)
            if find_slurp() is None:
                self.mode_buttons[MODE_REGION].set_sensitive(False)
                self.mode_buttons[MODE_REGION].set_tooltip_text(
                    "Install slurp to record a region"
                )
            return row

        def build_popover(self) -> None:
            """The popover: what to record, its one option, the audio and the start button."""
            self.choices = self.gtk.StringList.new([ALL_OUTPUTS])
            self.dropdown = self.make_dropdown(self.choices)
            self.window_names = self.gtk.StringList.new([NO_WINDOWS])
            self.window_dropdown = self.make_dropdown(self.window_names)
            self.window_dropdown.connect("notify::selected", self.suggest_window_audio)
            self.audio_names = self.gtk.StringList.new([NO_AUDIO])
            self.audio_dropdown = self.make_dropdown(self.audio_names)
            hint = self.gtk.Label(
                label="Drag over the screen to choose the area. Esc cancels.",
                xalign=0,
                wrap=True,
                max_width_chars=32,
            )
            hint.add_css_class("screen-recorder-hint")
            self.options = self.gtk.Stack()
            self.options.add_named(
                self.make_field("Monitor", self.dropdown), MODE_SCREEN
            )
            self.options.add_named(
                self.make_field("Window", self.window_dropdown), MODE_WINDOW
            )
            self.options.add_named(self.make_field("Area", hint), MODE_REGION)
            self.start_button = self.gtk.Button()
            self.start_button.add_css_class("suggested-action")
            self.start_button.add_css_class("screen-recorder-start")
            self.start_button.connect("clicked", self.on_start_clicked)
            self.add_cursor_effect(self.start_button)
            switcher = self.make_mode_switcher()
            box = self.popover_box()
            box.append(switcher)
            box.append(self.options)
            box.append(self.make_field("Audio", self.audio_dropdown))
            box.append(self.start_button)
            self.attach_popover(box)
            self.mode_buttons[self.mode].set_active(True)
            self.show_mode()

        def on_mode_toggled(self, button, mode: str) -> None:
            """Switch to the mode whose button became active."""
            if button.get_active():
                self.mode = mode
                self.show_mode()
                self.suggest_window_audio()

        def suggest_window_audio(self, *_) -> None:
            """In window mode, select the audio of the window's application if it has any."""
            if self.mode != MODE_WINDOW:
                return
            picked = self.window_dropdown.get_selected()
            if picked >= len(self.window_choices):
                return
            pid = self.window_pids.get(self.window_choices[picked][1])
            wanted = window_audio(pid, self.audio_choices)
            for index, (_, name) in enumerate(self.audio_choices):
                if wanted is not None and name == wanted:
                    self.audio_dropdown.set_selected(index)

        def show_mode(self) -> None:
            """Show the option of the current mode and name the start button after it."""
            self.options.set_visible_child_name(self.mode)
            self.start_button.set_label(START_LABELS[self.mode])
            no_window = self.mode == MODE_WINDOW and not self.window_choices
            self.window_dropdown.set_sensitive(bool(self.window_choices))
            self.start_button.set_sensitive(not no_window)

        def fetch_outputs(self) -> None:
            """Worker thread: ask jff for the monitors and the windows and the sound
            server for the audio sources, then open the popover."""
            try:
                names = output_names(self.ipc.list_outputs())
            except Exception as err:
                self.logger.error(f"Screen recorder could not list outputs: {err}")
                names = []
            pids = {}
            try:
                listed = self.ipc.list_windows() or []
                windows = build_window_choices(listed)
                pids = {str(w.get("id")): w.get("pid") for w in listed}
            except Exception as err:
                self.logger.error(f"Screen recorder could not list windows: {err}")
                windows = []
            audio = self.read_audio_choices()
            self.schedule_in_gtk_thread(self.show_popover, names, audio, windows, pids)

        def show_popover(self, names, audio, windows=None, pids=None) -> None:
            """Fill the dropdowns and open the popover (GTK thread).

            The window dropdown always starts on the first window: a window is not remembered.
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
            # The "no window" entry has no place here: the mode buttons say it.
            self.window_choices = [c for c in windows or [] if c[1] is not None]
            self.window_names.splice(
                0,
                self.window_names.get_n_items(),
                [label for label, _ in self.window_choices] or [NO_WINDOWS],
            )
            self.window_pids = pids or {}
            self.window_dropdown.set_selected(0)
            self.show_mode()
            wanted = (
                self.selected_audio
                if self.audio_remembered
                else default_audio(self.audio_default, audio)
            )
            self.fill_audio(audio, wanted)
            self.suggest_window_audio()
            self.popover.popup()

        def on_start_clicked(self, *_) -> None:
            """Start recording what the current mode shows."""
            if self.mode == MODE_REGION:
                self.on_region_clicked()
                return
            self.remember_audio()
            output = window = None
            if self.mode == MODE_WINDOW:
                picked = self.window_dropdown.get_selected()
                if picked >= len(self.window_choices):
                    return
                window = self.window_choices[picked][1]
            else:
                chosen = self.dropdown.get_selected()
                self.selected_output = (
                    None if chosen == 0 else self.choices.get_string(chosen)
                )
                output = self.selected_output
            self.popover.popdown()
            self.start_recording(output, self.selected_audio, window)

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
            """Select a region with slurp, then record it."""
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
            encoder = usable_helper()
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
                if settings.audio and settings.audio.startswith(APP_PREFIX):
                    with AppCapture(settings.audio, self.logger) as source:
                        recorder = DesktopRecorder(
                            replace(settings, audio=source), self.logger, region
                        )
                        files = recorder.run(stop_event)
                else:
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
                self.notify_saved(files)
            else:
                self.logger.warning("Screen recorder: stopped without writing a file")
                self.notify_send(
                    "Screen recorder", "Nothing was recorded.", "dialog-warning"
                )

        def notify_saved(self, files) -> None:
            """Say where the recording is; clicking the notification opens the folder."""
            self.logger.info(f"Screen recorder: saved {', '.join(files)}")
            try:
                self.saved.send(files)
            except Exception as err:
                self.logger.error(f"Screen recorder: notification failed: {err}")
                self.notify_send(SAVED_TITLE, saved_body(files), "media-record")

        def on_disable(self) -> None:
            """Stop a running recording so its file is closed properly."""
            self.saved.close()
            if self.popover is not None:
                self.popover.unparent()
                self.popover = None
            if self.stop_event is not None:
                self.stop_event.set()

    return ScreenRecorderPlugin
