from src.shared.i18n import tr




def get_plugin_metadata(_):
    about = (
        "A shortcut that shows the last clipboard entries at the text cursor. Press it "
        "again for the next one, let go to paste it."
    )
    return {
        "id": "org.jfshell.plugin.clipboard_cycle",
        "name": "Clipboard Cycle",
        "version": "2.0.0",
        "enabled": True,
        "deps": ["clipboard"],
        "description": about,
    }


def get_plugin_class():
    from src.plugins.core._base import BasePlugin
    from src.shared.global_hotkeys import GlobalHotkeys, parse

    from . import _clipboard_helpers as clips
    from ._cycle import as_item, choices

    TITLE = tr("Clipboard cycle")
    # What jff answers when it knows lists but can't show one now
    NOT_NOW = ("nothing can be picked", "no window")

    class ClipboardCycle(BasePlugin):
        """jff draws the list, takes its keys and puts the text in the field. This knows
        the history, and pastes what jff can't insert."""

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            # The entries of the open list, and the window it is for
            self.shown = None
            self.window = None
            # How far to go once the history is read, None when it is not being read
            self._waiting = None
            self._held = False
            self._to_paste = None

        def on_start(self):
            shortcut = self.setting(["shortcut"])
            named = [(shortcut, tr("Paste from the clipboard history"), 1)]
            back = self.setting(["shortcut_back"]).strip()
            if back:
                named.append(
                    (back, tr("Paste from the clipboard history, backwards"), -1)
                )
            self.hotkeys = GlobalHotkeys("org.jfshell", self._tell)
            added = [
                self.hotkeys.add(
                    keys, about, lambda by=by: self.on_press(by), self.on_release
                )
                for keys, about, by in named
            ]
            if not any(added):
                return
            # Without a key to let go of, Enter picks.
            self.hold = bool((parse(shortcut) or (0, 0, 0))[2])
            self.ipc_server.add_event_subscriber("list-picked", self._on_picked)
            if self.hotkeys.open():
                # Text fields have to know in time that jff can put text in them.
                self._ask(self.ipc.pick_list([], self.hold))

        def on_disable(self):
            self.hotkeys.close()

        def _tell(self, problem):
            self.logger.warning(f"{TITLE}: {problem}")
            self.notify_send(TITLE, problem)

        def _ask(self, problem):
            """True when jff did it."""
            if problem and not problem.startswith(NOT_NOW):
                self.logger.error(f"{TITLE}: {problem}")
                self._tell(
                    tr("This needs the newest jff. Install it, then restart jff.")
                )
            return not problem

        @property
        def client(self):
            return self.plugins["clipboard"]

        # The shortcut

        def on_press(self, by):
            self._held = True
            if self._waiting is not None:
                self._waiting += by
                return
            if self.shown is not None:
                if not self.ipc.pick_list_step(by):
                    return
                # It was closed, and the news of that is still on its way.
                self.shown = None
            self.window = self.ipc.get_focused_window()
            if not self.window:
                return
            self._waiting = min(by, 0)
            self.run_in_async_task(self._read(), on_finish=self._show)

        def on_release(self):
            self._held = False
            if self._to_paste is not None:
                window, self._to_paste = self._to_paste, None
                self._paste(window)

        async def _read(self):
            try:
                return await self.client.server.get_items()
            except Exception as e:
                self.logger.error(f"{TITLE}: could not read the history: {e}")
                return []

        def _show(self, entries):
            steps, self._waiting = self._waiting, None
            found = choices(
                entries, min(20, self.setting(["entries"])), self.setting(["pictures"])
            )
            if not found:
                self.notify_send(TITLE, tr("There is nothing in the history to paste."))
                return
            app = self.window.get("app_id") or ""
            terminal = clips.is_terminal(app, self.client.more_terminals)
            self.shown = found
            items = [as_item(clip, terminal) for clip in found]
            if not self._ask(self.ipc.pick_list(items, self.hold)):
                self.shown = None
            elif steps:
                self.ipc.pick_list_step(steps)

        # The end

        def _on_picked(self, message):
            """In the thread of the ipc server."""
            self.schedule_in_gtk_thread(self._picked, message)

        def _picked(self, message):
            shown, self.shown = self.shown, None
            index = message.get("index")
            if shown is None or index is None or index >= len(shown):
                return
            # It is the clipboard now, and the newest of the history.
            copied = self.client.copy_unfocused(shown[index])
            if message.get("inserted"):
                return
            if not copied:
                self._tell(tr("wl-copy is missing. Install wl-clipboard."))
                return
            self._paste(self.window)

        def _paste(self, window):
            if self._held:
                # jff can't press V while the user still does.
                self._to_paste = window
                return
            now = self.ipc.get_focused_window()
            if not now or now.get("id") != window.get("id"):
                return
            app = window.get("app_id") or ""
            problem = self.ipc.type_key_only(
                clips.paste_key(app, self.client.more_terminals)
            )
            if problem:
                self._tell(tr("Copied, but not pasted: {problem}", problem=problem))

    return ClipboardCycle
