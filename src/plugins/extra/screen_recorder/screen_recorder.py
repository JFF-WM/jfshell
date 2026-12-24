from src.shared.i18n import tr




def get_plugin_metadata(panel):
    id = "org.jfshell.plugin.screen_recorder"
    description = (
        "Systray button that records the whole desktop, one monitor, one window "
        "or a region selected with slurp to a video file on the GPU. The plugin "
        "build step for its jff-desktop-encode helper runs automatically."
    )
    container, id = panel.config_handler.get_plugin_container("top-panel-systray", id)
    # Starts hidden. The panel icons of the Home page show it.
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
    import shutil
    import threading
    from dataclasses import replace
    from datetime import datetime

    from gi.repository import Gdk
    from src.plugins.core._base import BasePlugin
    from src.shared.layer_keyboard import with_keyboard
    from . import _stage as stage
    from ._app_audio import APP_PREFIX, AppCapture, list_app_choices, window_audio
    from ._audio import default_audio, list_audio_choices, split_choices
    from ._build import (
        INSTALL_HINT,
        build_encoder,
        current_helper,
        missing_requirements,
        usable_helper,
    )
    from ._meter import Meter
    from ._recents import read_recents
    from ._recording import (
        RecorderError,
        RecordingSettings,
        build_settings,
        data_home,
        output_path,
    )
    from ._region import find_slurp, select_region
    from ._saved import TITLE as SAVED_TITLE
    from ._saved import SavedNotifier, body as saved_body, open_folder
    from ._session import DesktopRecorder
    from ._view import (
        COMPUTER,
        MICROPHONE,
        PICTURE,
        REGION,
        WINDOW,
        Options,
        RecorderView,
    )
    from ._windows import window_cards

    PLUGIN_ID = "org.jfshell.plugin.screen_recorder"
    ICON_IDLE = "media-record-symbolic"
    ICON_RECORDING = "media-playback-stop-symbolic"
    ICON_PAUSED = "media-playback-pause-symbolic"
    ICON_SETUP = "dialog-warning-symbolic"
    TIP_IDLE = tr("Record the screen")
    TIP_SETUP = tr("Building the screen recording encoder")
    TIP_FAILED = tr("The screen recording encoder could not be built")
    MIDDLE_BUTTON = 2
    # Time for the popover to be gone from the screen before the first picture.
    CLOSE_MS = 250
    PROGRESS_MS = 500

    class ScreenRecorderPlugin(BasePlugin):
        """Panel button that records the monitors, one of them, a window or a region
        to a video file. Its popover chooses what, and shows a running recording.

        Threading: the compositor, the sound server and ffmpeg are asked on worker
        threads; every widget is changed on the GTK thread.
        """

        def on_start(self):
            """Create the systray button and register the settings."""
            self.recording = False
            # What is being recorded, in words
            self.recording_title = ""
            self.stop_event = None
            self.pause_event = threading.Event()
            self.recorder = None
            self.discarding = False
            self.waiting = None
            self.waiting_timer = 0
            self.progress_timer = 0
            self.audio_choices = []
            self.audio_timer = False
            self.reading_audio = False
            self.audio_read = False
            self.sound_before = None
            self.saved = SavedNotifier(self.logger)
            self.meter = Meter(
                lambda *level: self.schedule_in_gtk_thread(self.show_level, *level)
            )
            self.popover = None
            self.view = None
            self.building = False
            self.selecting = False
            # Who asked for the next recording, see ``record_for``
            self.receiver = None
            self.needs_build = current_helper() is None
            self.btn = self.gtk.Button()
            self.btn.add_css_class("panel-button")
            self.btn.add_css_class("screen-recorder-button")
            self.btn.set_icon_name(ICON_SETUP if self.needs_build else ICON_IDLE)
            self.btn.set_tooltip_text(TIP_SETUP if self.needs_build else TIP_IDLE)
            self.btn.connect("clicked", self.on_clicked)
            middle = self.gtk.GestureClick()
            middle.set_button(MIDDLE_BUTTON)
            middle.connect("released", lambda *_: self.stop())
            self.btn.add_controller(middle)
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

        # ---- Building the encoder ----------------------------------------

        def build_setup_popover(self) -> None:
            """The popover shown while the encoder is built, with a retry if that fails."""
            text = tr(
                "Recording needs the GPU encoder, jff-desktop-encode. It is built from the source that comes with this plugin, which needs a C compiler, make, pkg-config and the ffmpeg development files. Nothing is installed system-wide: the program goes to {data_home}/bin.",
                data_home=data_home(),
            )
            self.setup_status = self.gtk.Label(
                label="", xalign=0, wrap=True, max_width_chars=36, selectable=True
            )
            self.build_button = self.gtk.Button(label=tr("Try again"))
            self.build_button.add_css_class("recorder-go")
            self.build_button.connect("clicked", self.on_build_clicked)
            box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 14)
            box.add_css_class("recorder")
            title = self.gtk.Label(label=tr("Screen recorder"), xalign=0)
            title.add_css_class("recorder-strong")
            box.append(title)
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
            self.setup_status.set_label(tr("Building, this takes a little while..."))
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
                    tr("Screen recorder"),
                    tr(
                        "Could not update the encoder, using the old one.\n{error}",
                        error=error,
                    ),
                    "dialog-warning",
                )
            else:
                self.logger.info(f"Screen recorder: built {path}")
            self.needs_build = False
            self.popover.unparent()
            self.view = None
            self.build_popover()
            self.btn.set_icon_name(ICON_IDLE)
            self.btn.set_tooltip_text(TIP_IDLE)
            try:
                self.read_settings()
            except RecorderError as err:
                self.logger.error(f"Screen recorder: {err}")

        # ---- The popover -------------------------------------------------

        def attach_popover(self, box) -> None:
            """Put ``box`` in a popover of the panel button."""
            self.popover = self.gtk.Popover()
            self.popover.set_child(box)
            self.popover.set_parent(self.btn)
            # The button's tooltip would cover the popover.
            self.popover.connect("notify::visible", self.on_popover_visible)

        def build_popover(self) -> None:
            """The popover of a recorder that can record."""
            self.view = RecorderView(
                self.on_action,
                self.add_cursor_effect,
                "" if find_slurp() else tr("Install slurp to record a region"),
            )
            self.attach_popover(self.view)

        def on_popover_visible(self, popover, _) -> None:
            """Listen to the sources and keep their list fresh only while it is open."""
            visible = popover.get_visible()
            self.btn.set_has_tooltip(not visible)
            if self.view is None:
                return
            if not visible:
                self.meter.stop()
                self.view.keep_recording()
                if not (self.recording or self.waiting or self.selecting):
                    self.hand_over(None)
                return
            self.listen()
            self.meter.start()
            if not self.audio_timer:
                self.audio_timer = True
                self.glib.timeout_add_seconds(1, self.refresh_audio)

        def on_action(self, action: str, value=None) -> None:
            """Everything the popover asks for goes through here."""
            if action == "record":
                self.on_record()
            elif action == "cancel":
                self.cancel_countdown()
            elif action == "pause":
                self.toggle_pause()
            elif action == "stop":
                self.stop()
            elif action == "discard":
                self.discarding = True
                self.stop()
            elif action == "sources":
                self.listen()
            elif action == "mode":
                self.suggest_window_audio()
            elif action == "options":
                self.save_options()
            elif action in ("folder", "play"):
                self.popover.popdown()
                self.open(value or self.folder())

        def open(self, path: str) -> None:
            """Open a recording or the folder with the user's own program."""
            try:
                open_folder(path)
            except OSError as err:
                self.logger.error(f"Screen recorder: can't open {path}: {err}")

        def on_clicked(self, *_) -> None:
            """Open the popover, or close it."""
            if self.popover.get_visible():
                self.popover.popdown()
            elif self.needs_build or self.recording or self.waiting:
                self.popover.popup()
            elif not self.selecting:
                self.run_in_thread(self.fetch)

        def record_for(self, receiver) -> str:
            """Opens the popover for a recording that another plugin keeps.

            Args:
                receiver: Called once with the files, or with None when there is
                    no recording after all.

            Returns:
                Why it can't be done now, "" when the popover opens.
            """
            if self.needs_build:
                return tr("The screen recorder is not ready yet")
            if self.recording or self.waiting or self.selecting or self.receiver:
                return tr("The screen recorder is busy")
            self.receiver = receiver
            # The popover needs its button, also when the user hides the icon.
            self.plugin_loader.tray.set_needed(PLUGIN_ID, True)
            self.run_in_thread(self.fetch)
            return ""

        def hand_over(self, files) -> bool:
            """Gives the files to who asked for them; False when nobody did."""
            receiver, self.receiver = self.receiver, None
            if receiver is None:
                return False
            self.plugin_loader.tray.set_needed(PLUGIN_ID, False)
            receiver(files)
            return True

        def fetch(self) -> None:
            """Worker thread: ask jff for the monitors and the windows and the sound
            server for the sources, then open the popover."""
            try:
                outputs = self.ipc.list_outputs() or []
            except Exception as err:
                self.logger.error(f"Screen recorder could not list outputs: {err}")
                outputs = []
            try:
                windows = window_cards(self.ipc.list_windows())
            except Exception as err:
                self.logger.error(f"Screen recorder could not list windows: {err}")
                windows = []
            audio = self.read_audio_choices()
            self.schedule_in_gtk_thread(self.show_popover, outputs, windows, audio)

        def show_popover(self, outputs, windows, audio) -> None:
            """Open the popover on what there is to record (GTK thread)."""
            if self.view is None or self.recording or self.selecting or self.waiting:
                self.hand_over(None)
                return
            self.fill_audio(audio)
            options = Options(
                fps=self.setting(["fps"]),
                crf=self.setting(["crf"]),
                cursor=self.setting(["cursor"]),
                countdown=self.setting(["countdown"]),
            )
            self.view.show_setup(outputs, windows, options)
            if self.receiver is None:
                self.popover.popup()
            else:
                # The click was in the window of the other plugin.
                panel = self.btn.get_root()
                with_keyboard(self.layer_shell, panel, self.popover.popup)
            self.run_in_thread(self.fetch_pictures, [card.id for card in windows])

        def fetch_pictures(self, windows) -> None:
            """Worker thread: the last recordings, then a picture of each window."""
            recents = read_recents(self.folder())
            self.schedule_in_gtk_thread(self.view.show_recents, recents)
            for window in windows:
                try:
                    picture = self.ipc.get_window_thumbnail(
                        int(window), PICTURE[0] * 2, PICTURE[1] * 2
                    )
                    if not picture:
                        continue
                    texture = Gdk.Texture.new_from_filename(picture["path"])
                except (ValueError, self.glib.Error) as err:
                    self.logger.warning(f"Screen recorder: window {window}: {err}")
                    continue
                self.schedule_in_gtk_thread(
                    self.view.set_window_picture, window, texture
                )

        def save_options(self) -> None:
            """Keep what the popover shows for the next time."""
            options = self.view.options
            for name in ("fps", "crf", "cursor", "countdown"):
                if getattr(options, name) != self.setting([name]):
                    self.set_plugin_setting([name], getattr(options, name))

        # ---- Sound -------------------------------------------------------

        def read_audio_choices(self):
            """Every audio entry: the devices and the applications that play now."""
            audio = []
            try:
                audio = list_audio_choices()
            except Exception as err:
                self.logger.error(
                    f"Screen recorder could not list audio sources: {err}"
                )
            try:
                audio = audio + list_app_choices()
            except Exception as err:
                self.logger.error(f"Screen recorder could not list applications: {err}")
            return audio

        def fill_audio(self, audio) -> None:
            """List the sources; what was chosen stays, the first time it is what the
            last recording had."""
            computer, microphones = split_choices(audio)
            rows = {COMPUTER: computer, MICROPHONE: microphones}
            self.audio_choices = audio
            wanted = [
                default_audio(part, audio)
                for part in stage.read_audio(self.setting(["audio"]))
            ]
            for name, choices in rows.items():
                row = self.view.sounds[name]
                if self.audio_read:
                    row.fill(choices, row.picked)
                    continue
                known = next((t for _, t in choices if t in wanted), None)
                row.fill(choices, known)
                row.switch(known is not None)
            self.audio_read = self.audio_read or bool(audio)
            self.listen()

        def refresh_audio(self) -> bool:
            """Timer (GTK thread): read the sources again while the popover is open."""
            if self.popover is None or not self.popover.get_visible():
                self.audio_timer = False
                return False
            if not self.reading_audio and not self.recording:
                self.reading_audio = True
                self.run_in_thread(self.reread_audio)
            return True

        def reread_audio(self) -> None:
            """Worker thread: list the sources, then update the rows."""
            audio = None
            try:
                audio = self.read_audio_choices()
            finally:
                self.schedule_in_gtk_thread(self.audio_reread, audio)

        def audio_reread(self, audio) -> None:
            """Show a changed list (GTK thread)."""
            self.reading_audio = False
            if audio is None or self.view is None or audio == self.audio_choices:
                return
            self.fill_audio(audio)

        def suggest_window_audio(self) -> None:
            """For a window, choose the sound of its application if it plays any, and
            go back to what was chosen for anything else."""
            if self.view is None:
                return
            wanted = None
            if self.view.mode == WINDOW and self.view.window:
                wanted = window_audio(self.view.window.pid, self.audio_choices)
            row = self.view.sounds[COMPUTER]
            if wanted is not None:
                if self.sound_before is None:
                    self.sound_before = row.picked
            else:
                wanted, self.sound_before = self.sound_before, None
            if wanted is not None and wanted != row.picked:
                row.fill(row.choices, wanted)
                self.listen()

        def chosen_audio(self) -> dict:
            """``{row: audio choice}`` of the rows that are on."""
            return {
                name: row.token
                for name, row in self.view.sounds.items()
                if row.token is not None
            }

        def listen(self) -> None:
            """The bars show the sources that are on."""
            if self.view is not None:
                self.meter.listen(self.chosen_audio())

        def show_level(self, name: str, level: float) -> None:
            if self.view is not None and self.popover.get_visible():
                self.view.show_level(name, level)

        def save_audio(self, chosen) -> None:
            """Keep the sources for the next start. An application is not kept: it is
            known by its process."""
            computer, _ = split_choices(self.audio_choices)
            first = computer[0][1] if computer else None
            parts = []
            for token in chosen.values():
                if token == first:
                    parts.append("desktop")
                elif not token.startswith(APP_PREFIX):
                    parts.append("mic" if token == "default" else token)
            if " ".join(parts) != self.setting(["audio"]):
                self.set_plugin_setting(["audio"], " ".join(parts))

        # ---- Starting ----------------------------------------------------

        def on_record(self) -> None:
            """The red button: record what the popover shows."""
            if self.recording or self.selecting or self.waiting:
                return
            view = self.view
            audio = self.chosen_audio()
            self.save_audio(audio)
            if view.mode == REGION:
                self.selecting = True
                self.popover.popdown()
                self.run_in_thread(self.pick_region)
                return
            if view.mode == WINDOW:
                if view.window is None:
                    return
                title = stage.recording_title(None, view.window.name, False)
                self.count_down(title, audio, window=view.window.id)
                return
            title = stage.recording_title(view.output, None, False)
            self.count_down(title, audio, output=view.output)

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
            """Record the selection, unless it was cancelled (GTK thread)."""
            self.selecting = False
            if self.popover is None:
                return
            if error:
                self.notify_send(tr("Screen recorder"), error, "dialog-error")
            if region is None or error:
                self.hand_over(None)
            else:
                title = stage.recording_title(None, None, True)
                self.count_down(
                    title, self.chosen_audio(), output=region.output, region=region
                )

        def count_down(self, title, audio, **what) -> None:
            """Show the seconds that are left, then start."""
            self.waiting = (title, audio, what)
            seconds = self.view.options.countdown
            if seconds > 0:
                self.view.show_countdown(seconds)
                self.popover.popup()
                self.waiting_timer = self.glib.timeout_add_seconds(
                    1, self.on_second, seconds - 1
                )
                return
            self.close_and_start()

        def on_second(self, left: int) -> bool:
            """Timer (GTK thread): one second of the countdown is over."""
            if left > 0:
                self.view.show_countdown(left)
                self.waiting_timer = self.glib.timeout_add_seconds(
                    1, self.on_second, left - 1
                )
            else:
                self.close_and_start()
            return False

        def close_and_start(self) -> None:
            self.popover.popdown()
            self.waiting_timer = self.glib.timeout_add(CLOSE_MS, self.start_waiting)

        def start_waiting(self) -> bool:
            """Timer (GTK thread): the popover is gone, record."""
            (title, audio, what), self.waiting = self.waiting, None
            self.waiting_timer = 0
            self.start_recording(title, audio, **what)
            return False

        def cancel_countdown(self) -> None:
            if self.waiting_timer:
                self.glib.source_remove(self.waiting_timer)
                self.waiting_timer = 0
            self.waiting = None
            if self.popover is not None:
                self.popover.popdown()

        def videos_dir(self) -> str:
            """The user's Videos folder, the home folder when there is none."""
            path = self.glib.get_user_special_dir(
                self.glib.UserDirectory.DIRECTORY_VIDEOS
            )
            return path or os.path.expanduser("~")

        def folder(self) -> str:
            """Where the recordings go."""
            chosen = self.setting(["output_dir"])
            return os.path.expanduser(chosen) if chosen else self.videos_dir()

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
            fps = self.setting(["fps"])
            crf = self.setting(["crf"])
            cursor = self.setting(["cursor"])
            linear = self.setting(["linear"])
            codec = self.setting(["codec"])
            encoder = usable_helper()
            if encoder is None:
                raise RecorderError("jff-desktop-encode is not installed")
            folder = self.folder()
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

        def start_recording(
            self, title, audio, output=None, window=None, region=None
        ) -> None:
            """Start a recording of one monitor, or of every monitor when None.

            The sound of every choice in ``audio`` goes into the file too, as one track.
            With a ``window`` id that window is recorded instead of the monitors.
            With a ``region`` only that part of the monitor ``output`` is recorded.
            """
            try:
                settings = self.read_settings(output, None, window)
            except RecorderError as err:
                self.notify_send(tr("Screen recorder"), str(err), "dialog-error")
                self.hand_over(None)
                return
            self.stop_event = threading.Event()
            self.pause_event = threading.Event()
            self.recording = True
            self.recording_title = title
            self.discarding = False
            self.set_icon(ICON_RECORDING)
            self.btn.add_css_class("recording")
            # The way to stop it has to be there, also for a hidden icon.
            self.plugin_loader.tray.set_needed(PLUGIN_ID, True)
            self.view.show_recording(title, settings.fps, list(audio))
            self.on_progress()
            self.progress_timer = self.glib.timeout_add(PROGRESS_MS, self.on_progress)
            self.run_in_thread(
                self.record, settings, list(audio.values()), self.stop_event, region
            )

        def set_icon(self, name: str) -> None:
            self.btn.set_icon_name(name)

        # ---- Recording ---------------------------------------------------

        def record(self, settings: RecordingSettings, audio, stop_event, region) -> None:
            """Worker thread: record until stopped, then report on the GTK thread."""
            files = []
            error = None
            try:
                if len(audio) > 1 or (audio and audio[0].startswith(APP_PREFIX)):
                    with AppCapture(audio, self.logger) as source:
                        files = self.run_recorder(settings, source, stop_event, region)
                else:
                    source = audio[0] if audio else None
                    files = self.run_recorder(settings, source, stop_event, region)
            except RecorderError as err:
                error = str(err)
            except Exception as err:
                self.logger.exception("Screen recorder crashed")
                error = str(err)
            self.schedule_in_gtk_thread(self.finished, files, error)

        def run_recorder(self, settings, source, stop_event, region):
            settings = replace(settings, audio=source)
            self.recorder = DesktopRecorder(settings, self.logger, region)
            return self.recorder.run(stop_event, self.pause_event)

        def on_progress(self) -> bool:
            """Timer (GTK thread): the time, the size and the space that is left."""
            if not self.recording or self.view is None:
                self.progress_timer = 0
                return False
            seconds = size = 0
            free = None
            if self.recorder is not None:
                seconds = self.recorder.position()
                for path in list(self.recorder.files):
                    try:
                        size += os.path.getsize(path)
                    except OSError:
                        pass
            try:
                free = shutil.disk_usage(self.folder()).free
            except OSError:
                pass
            paused = self.pause_event.is_set()
            self.view.show_progress(seconds, size, free, paused)
            state = tr("Paused at") if paused else tr("Recording")
            self.btn.set_tooltip_text(
                tr(
                    "{state} {time_text}. Middle click stops it",
                    state=state,
                    time_text=stage.time_text(seconds),
                )
            )
            return True

        def toggle_pause(self) -> None:
            if not self.recording:
                return
            if self.pause_event.is_set():
                self.pause_event.clear()
                self.set_icon(ICON_RECORDING)
            else:
                self.pause_event.set()
                self.set_icon(ICON_PAUSED)
            self.view.keep_recording()
            self.on_progress()

        def stop(self) -> None:
            """Ask the running recording to end. ``finished`` follows."""
            if not self.recording or self.stop_event.is_set():
                return
            self.view.set_busy(True)
            self.stop_event.set()

        def finished(self, files, error) -> None:
            """Back to the idle button and tell the user how it went (GTK thread)."""
            self.recording = False
            self.stop_event = None
            self.recorder = None
            self.set_icon(ICON_IDLE)
            self.btn.set_tooltip_text(TIP_IDLE)
            self.btn.remove_css_class("recording")
            self.plugin_loader.tray.set_needed(PLUGIN_ID, False)
            # Before the popover closes, which would hand over nothing.
            wanted = files if files and not self.discarding and not error else None
            handed = self.hand_over(wanted)
            if self.popover is not None:
                self.popover.popdown()
            if self.discarding:
                self.delete(files)
            elif error:
                self.notify_send(tr("Recording failed"), error, "dialog-error")
            elif files:
                if not handed:
                    self.notify_saved(files)
            else:
                self.logger.warning("Screen recorder: stopped without writing a file")
                self.notify_send(
                    tr("Screen recorder"), tr("Nothing was recorded."), "dialog-warning"
                )

        def delete(self, files) -> None:
            """Remove the files of a recording the user discarded."""
            for path in files:
                try:
                    os.unlink(path)
                    self.logger.info(f"Screen recorder: discarded {path}")
                except OSError as err:
                    self.logger.error(f"Screen recorder: can't delete {path}: {err}")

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
            self.meter.stop()
            self.cancel_countdown()
            if self.popover is not None:
                self.popover.unparent()
                self.popover = None
            self.view = None
            if self.stop_event is not None:
                self.stop_event.set()

    return ScreenRecorderPlugin
