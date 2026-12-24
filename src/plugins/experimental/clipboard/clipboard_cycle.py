def get_plugin_metadata(_):
    about = (
        "A shortcut that pastes the newest clipboard entry, and each time after "
        "that takes it back and pastes the one before."
    )
    return {
        "id": "org.jfshell.plugin.clipboard_cycle",
        "name": "Clipboard Cycle",
        "version": "1.0.0",
        "enabled": True,
        "deps": ["clipboard", "css_generator"],
        "description": about,
    }


def get_plugin_class():
    from gi.repository import GLib

    from src.plugins.core._base import BasePlugin
    from src.shared.global_hotkeys import GlobalHotkeys

    from . import _clipboard_helpers as clips
    from ._cycle import Cycle, choices, undo_key
    from ._cycle_strip import CycleStrip

    TITLE = "Clipboard cycle"
    # An app needs a moment to take the last entry back.
    UNDO_MS = 60

    class ClipboardCycle(BasePlugin):
        """Copies on the press of the shortcut and pastes on its release: jff can't
        press V in the app while the user still holds it."""

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.cycle = None
            self.strip = None
            self._loading = False
            self._held = False
            self._undoing = False
            self._end_source = 0

        def on_start(self):
            self.plugins["css_generator"].install_css("clipboard-cycle.css")
            self.hotkeys = GlobalHotkeys("org.jfshell", self._tell)
            named = [(self.setting(["shortcut"]), "Paste from the clipboard history", 1)]
            back = self.setting(["shortcut_back"]).strip()
            if back:
                named.append((back, "Paste from the clipboard history, backwards", -1))
            added = [
                self.hotkeys.add(
                    keys, about, lambda by=by: self.on_press(by), self.on_release
                )
                for keys, about, by in named
            ]
            if any(added):
                self.hotkeys.open()

        def on_disable(self):
            self.hotkeys.close()
            self._end()
            if self.strip is not None:
                self.strip.destroy()
                self.strip = None

        def _tell(self, problem):
            self.logger.warning(f"{TITLE}: {problem}")
            self.notify_send(TITLE, problem)

        @property
        def client(self):
            return self.plugins["clipboard"]

        # The shortcut

        def on_press(self, by):
            self._held = True
            window = self.ipc.get_focused_window()
            if self.cycle and (
                not window or window.get("id") != self.cycle.window.get("id")
            ):
                # What was pasted elsewhere stays there.
                self._end()
            if not window or self._loading:
                return
            if self.cycle is not None:
                self._step(by)
                return
            self._loading = True
            self.run_in_async_task(
                self._read(),
                on_finish=lambda items: self._begin(items, window, by),
            )

        async def _read(self):
            try:
                return await self.client.server.get_items()
            except Exception as e:
                self.logger.error(f"{TITLE}: could not read the history: {e}")
                return []

        def on_release(self):
            self._held = False
            self._paste()

        def _begin(self, items, window, by):
            self._loading = False
            found = choices(
                items,
                min(20, self.setting(["entries"])),
                self.setting(["pictures"]),
                clips.is_terminal(window.get("app_id") or "", self.client.more_terminals),
            )
            if not found:
                self.notify_send(TITLE, "There is nothing in the history to paste here.")
                return
            self.client.server.hold_order([clip.content for clip in found])
            self.cycle = Cycle(found, window)
            self._step(by)
            self._paste()

        def _step(self, by):
            clip = self.cycle.step(by)
            if not self.client.copy_unfocused(clip):
                self._tell("wl-copy is missing. Install wl-clipboard.")
                self._end()
                return
            if self.strip is None:
                self.strip = CycleStrip(self.layer_shell)
            self.strip.show_place(self.cycle.clips, self.cycle.index)
            self._end_later()

        # Pasting

        def _paste(self):
            """Takes back what is in the app, then pastes the entry that is due."""
            cycle = self.cycle
            if cycle is None or not cycle.due or self._held or self._undoing:
                return
            window = self.ipc.get_focused_window()
            if not window or window.get("id") != cycle.window.get("id"):
                self._end()
                return
            app = window.get("app_id") or ""
            if cycle.pasted is not None:
                key, times = undo_key(cycle.pasted, app, self.client.more_terminals)
                cycle.pasted = None
                if not self._press(key, times):
                    return
                self._undoing = True
                GLib.timeout_add(UNDO_MS, self._undone)
                return
            if self._press(clips.paste_key(app, self.client.more_terminals)):
                cycle.due = False
                cycle.pasted = cycle.clip
                self._end_later()

        def _undone(self):
            self._undoing = False
            self._paste()
            return False

        def _press(self, key, times=1):
            problem = self.ipc.type_key_only(key, times)
            if "held down" in problem:
                # Pressed again just now, its release pastes.
                return False
            if problem:
                self._tell(f"Copied, but not pasted: {problem}")
                self._end()
            return not problem

        # The end

        def _end_later(self):
            if self._end_source:
                GLib.source_remove(self._end_source)
            seconds = max(1, min(10, self.setting(["seconds"])))
            self._end_source = GLib.timeout_add(seconds * 1000, self._time_is_up)

        def _time_is_up(self):
            if self._held:
                return True
            self._end_source = 0
            self._end()
            return False

        def _end(self):
            """The entry stays, and is the newest of the history from now on."""
            if self._end_source:
                GLib.source_remove(self._end_source)
                self._end_source = 0
            if self.strip is not None:
                self.strip.set_visible(False)
            cycle, self.cycle = self.cycle, None
            if cycle is None:
                return
            server = self.client.server
            server.hold_order([])
            if cycle.pasted is not None:
                self.run_in_async_task(
                    server.touch_item(cycle.pasted.content),
                    on_finish=lambda _: server._changed(),
                )

    return ClipboardCycle
