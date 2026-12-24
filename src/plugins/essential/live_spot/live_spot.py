def get_plugin_metadata(panel):
    about = (
        "The one thing that matters now, at the left of the single panel: a "
        "recording, a reminder, the microphone, a phone cast, media or an update, "
        "and the weather when nothing goes on."
    )
    from src.core.panel_mode import is_single_mode

    return {
        "id": "org.jfshell.plugin.live_spot",
        "name": "Live Spot",
        "version": "1.0.0",
        "enabled": True,
        # The classic panels have the window title and the menu bar there.
        "container": "single-panel-start" if is_single_mode(panel) else "background",
        "index": 2,
        "priority": 980,
        "deps": ["css_generator", "event_manager"],
        "description": about,
    }


def get_plugin_class():
    import time
    from datetime import datetime

    from src.core.panel_mode import is_single_mode, single_panel_metrics
    from src.plugins.core._base import BasePlugin
    from src.shared.popover_beside import popup_beside
    from . import _model as model
    from ._microphone import MicrophoneWatch, set_muted
    from ._view import SpotView

    CAST_APP = "jff.phone-cast"
    TICK_MS = 1000
    # Time for a player or the recorder to answer a button.
    AFTER_ACTION_MS = 350
    # A reminder further away than this is not worth a line.
    NEXT_DAYS = 7

    class LiveSpotPlugin(BasePlugin):
        """Shows one of the things going on (see ``_model.Chooser``).

        It keeps no state of its own about them: every second it reads what the
        other plugins already know. Only the microphone and the phone cast are
        followed here, both from events.
        """

        NAME = "live_spot"
        EVENTS = ("view-mapped", "view-unmapped", "view-app-id-changed")

        def on_start(self):
            self.view = None
            self.watch = None
            self.tick_source = 0
            self.soon_source = 0
            if not is_single_mode(self._panel_instance):
                return
            self.chooser = model.Chooser()
            self.order = []
            self.listening = []
            self.casts = []
            # Key of a thing that goes on -> when it was seen first
            self.since = {}
            # Player -> when it stopped playing, None while it plays
            self.paused = {}
            self.players_seen = None
            self.players_at = 0.0
            self.reminder_seconds = 60 * int(self.setting(["reminder_minutes"]))
            self.show_media = bool(self.setting(["show_media"]))
            self.show_weather = bool(self.setting(["show_weather"]))

            metrics = single_panel_metrics(self._panel_instance.config_handler)
            self.view = SpotView(
                metrics["panel_height"],
                int(self.setting(["max_chars"])),
                self.on_action,
                self.on_step,
                self.on_hide,
                self.gtk_helper.add_cursor_effect,
            )
            self.main_widget = (self.view, "append")
            self.plugins["css_generator"].install_css("live_spot.css")
            if self.setting(["show_microphone"]):
                self.watch = MicrophoneWatch(
                    lambda found: self.schedule_in_gtk_thread(self.on_listening, found),
                    [str(n) for n in self.setting(["ignored_microphone_apps"]) or []],
                )
            manager = self.plugins.get("event_manager")
            if manager:
                for event in self.EVENTS:
                    manager.subscribe_to_event(event, self.on_window, self.NAME)
            self.run_in_thread(self.read_casts)
            self.tick_source = self.glib.timeout_add(TICK_MS, self.tick)

        def on_disable(self):
            if self.view is None:
                return
            if self.watch is not None:
                self.watch.stop()
            manager = self.plugins.get("event_manager")
            if manager:
                for event in self.EVENTS:
                    manager.unsubscribe_from_event(event, self.on_window)
            for name in ("tick_source", "soon_source"):
                if getattr(self, name):
                    self.glib.source_remove(getattr(self, name))
                    setattr(self, name, 0)
            self.view.close_menu()
            self.view = None

        # ---- What goes on -------------------------------------------------

        def tick(self) -> bool:
            if self.view is None:
                return False
            self.refresh()
            return True

        def refresh(self) -> None:
            now = time.monotonic()
            items = []
            for source in (
                self.recording,
                self.reminder,
                self.microphone,
                self.cast,
                self.media,
                self.update,
                self.idle,
            ):
                try:
                    item = source(now)
                except Exception as e:
                    self.logger.debug(f"Live spot: {source.__name__} failed: {e}")
                    continue
                if item is not None:
                    items.append(item)
            self.order, index = self.chooser.choose(items, now)
            self.view.show_items(self.order, index)

        def running(self, key, on, now):
            """How long ``key`` has been going on, None when it does not."""
            if not on:
                self.since.pop(key, None)
                return None
            return now - self.since.setdefault(key, now)

        def recording(self, _now):
            recorder = self.plugins.get("screen_recorder")
            if recorder is None or not recorder.recording:
                return None
            running = recorder.recorder
            return model.recording_item(
                recorder.recording_title,
                running.position() if running is not None else 0,
                recorder.pause_event.is_set(),
            )

        def next_note(self):
            """The note that reminds next, and the plugin that has it."""
            notes = self.plugins.get("notes")
            present = time.time()
            coming = [
                n for n in getattr(notes, "notes", ()) if n.next_reminder > present
            ]
            if not coming:
                return None, None
            return min(coming, key=lambda n: n.next_reminder), notes

        def reminder(self, _now):
            note, notes = self.next_note()
            present = time.time()
            if note is None or note.next_reminder - present > self.reminder_seconds:
                return None
            return model.reminder_item(
                note.id, notes.note_title(note), note.next_reminder, present
            )

        def microphone(self, now):
            user = self.listening[0] if self.listening else None
            seconds = self.running("microphone", user is not None, now)
            if user is None:
                return None
            return model.microphone_item(user.app, seconds, user.muted)

        def cast(self, now):
            seconds = self.running("cast", bool(self.casts), now)
            return None if seconds is None else model.cast_item(seconds)

        def media(self, now):
            if not self.show_media:
                return None
            plugin = self.plugins.get("now_playing")
            players = getattr(plugin, "players", None) or {}
            if players is not self.players_seen:
                # Read again: the positions in it are of this moment.
                self.players_seen, self.players_at = players, now
            for name in [n for n in self.paused if n not in players]:
                del self.paused[name]
            for name, data in players.items():
                if data["status"] == "Playing":
                    self.paused[name] = None
                elif name in self.paused and self.paused[name] is None:
                    self.paused[name] = now
            live = [
                name
                for name, since in self.paused.items()
                if since is None or now - since < model.PAUSED_SECONDS
            ]
            if not live:
                return None
            playing = [n for n in live if self.paused[n] is None]
            choice = playing or live
            name = plugin.main if plugin.main in choice else choice[0]
            return model.media_item(
                name, plugin.name_of(name), players[name], now - self.players_at
            )

        def update(self, now):
            updates = self.plugins.get("universal_update")
            on = bool(getattr(updates, "terminal_pid", None))
            seconds = self.running("update", on, now)
            return None if seconds is None else model.update_item(seconds)

        def idle(self, _now):
            note, notes = self.next_note()
            if note is not None and note.next_reminder - time.time() > NEXT_DAYS * 86400:
                note = None
            weather = self.plugins.get("weather") if self.show_weather else None
            sky = weather.summary() if weather is not None else None
            if sky is None:
                if note is None:
                    return None
                return model.next_note_item(
                    notes.note_title(note), notes.when(note.next_reminder)
                )
            detail = f"{sky['place']} · {sky['range']}" if sky["range"] else sky["place"]
            if note is not None:
                detail = f"{notes.when(note.next_reminder)} · {notes.note_title(note)}"
            words = model.sky_words(
                sky["label"], sky["rain_from"], datetime.now(), sky["symbol"] or ""
            )
            return model.idle_item(sky["temperature"], words, sky["symbol"], detail)

        # ---- Events -------------------------------------------------------

        def on_listening(self, found) -> None:
            if self.view is not None:
                self.listening = found
                self.refresh()

        def on_window(self, message) -> None:
            view = message.get("view") or {}
            cast = (view.get("app-id") or view.get("app_id")) == CAST_APP
            if cast or view.get("id") in self.casts:
                self.run_in_thread(self.read_casts)

        def read_casts(self) -> None:
            """Worker thread: the windows that show a phone."""
            windows = self.ipc.list_windows() or []
            found = [w["id"] for w in windows if w.get("app_id") == CAST_APP]
            self.schedule_in_gtk_thread(self.set_casts, found)

        def set_casts(self, found) -> None:
            if self.view is not None:
                self.casts = found
                self.refresh()

        # ---- What the user does -------------------------------------------

        def on_step(self, by: int) -> bool:
            self.chooser.step(self.order, by, time.monotonic())
            self.refresh()
            return True

        def on_hide(self, key: str) -> None:
            self.chooser.hide(key)
            self.refresh()

        def on_action(self, key: str, action: str) -> None:
            kind, _, rest = key.partition(":")
            try:
                getattr(self, f"act_{'open_' if action == 'open' else ''}{kind}")(
                    action, rest
                )
            except Exception as e:
                self.logger.error(f"Live spot: {action} of {key} failed: {e}")
            self.refresh_soon()

        def refresh_soon(self) -> None:
            def later():
                self.soon_source = 0
                if self.view is not None:
                    self.refresh()
                return False

            if not self.soon_source:
                self.soon_source = self.glib.timeout_add(AFTER_ACTION_MS, later)

        def open_page(self, page: str) -> None:
            calendar = self.plugins.get("calendar")
            if calendar is not None:
                calendar.open_page(page, self.view)

        def focus_process(self, pid) -> None:
            """The window of a process, or of the one that started it."""
            from src.plugins.essential.dock_taskbar._audio import (
                owning_pid,
                process_parents,
            )

            windows = {w.get("pid"): w["id"] for w in self.ipc.list_windows() or []}
            owner = owning_pid(pid, set(windows), process_parents())
            if owner is not None:
                self.ipc.set_focus(windows[owner])

        def act_open_recording(self, _action, _rest):
            popover = self.plugins["screen_recorder"].popover
            if popover is not None:
                popup_beside(popover, self.view)

        def act_recording(self, action, _rest):
            recorder = self.plugins["screen_recorder"]
            if action == "pause":
                recorder.toggle_pause()
            else:
                recorder.stop()

        def act_open_note(self, _action, rest):
            self.plugins["notes"].open_note(int(rest.split(":")[0]))

        def act_note(self, action, rest):
            note_id, at = (int(part) for part in rest.split(":"))
            notes = self.plugins["notes"]
            if action == "done":
                notes.finish_early(note_id, at)
            else:
                notes.postpone(note_id, at)

        def act_open_microphone(self, _action, _rest):
            if self.listening:
                self.run_in_thread(self.focus_process, self.listening[0].pid)

        def act_microphone(self, _action, _rest):
            if self.listening:
                user = self.listening[0]
                self.run_in_thread(set_muted, user.source, not user.muted)

        def act_open_cast(self, _action, _rest):
            if self.casts:
                self.ipc.set_focus(self.casts[0])

        def act_cast(self, _action, _rest):
            self.ipc.stop_phone_cast()

        def act_open_media(self, _action, _rest):
            self.open_page("now_playing")

        def act_media(self, action, rest):
            self.plugins["now_playing"].control(action, rest)

        def act_open_update(self, _action, _rest):
            pid = self.plugins["universal_update"].terminal_pid
            if pid:
                self.run_in_thread(self.focus_process, pid)

        def act_open_idle(self, _action, _rest):
            weather = self.plugins.get("weather")
            if self.show_weather and weather is not None and weather.forecast:
                self.open_page(weather.PAGE_ID)
                return
            note, notes = self.next_note()
            if note is not None:
                notes.open_note(note.id)

    return LiveSpotPlugin
