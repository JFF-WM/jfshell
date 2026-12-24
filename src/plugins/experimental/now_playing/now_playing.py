from src.shared.i18n import tr




def get_plugin_metadata(_):
    """
    Returns the metadata for the Now Playing plugin.
    """
    return {
        "id": "org.jfshell.plugin.now_playing",
        "name": "Media Player",
        "version": "4.0.0",
        "index": 20,
        "description": "Media page in the clock popover: the player in use with its cover, position and controls, the other open players and the sound output.",
        "container": "background",
        "deps": ["css_generator", "calendar"],
        "enabled": True,
    }


def get_plugin_class():
    """
    Defines and returns the MediaPlugin class with deferred imports.
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk
    from src.plugins.core._base import BasePlugin
    from src.shared.cover_store import CoverStore
    from src.shared.dbus_helpers import DbusHelpers
    from dbus_fast.aio import MessageBus
    from dbus_fast import BusType
    from ._player_format import pick_main, pick_window, player_name
    from ._view import MediaPage

    PAGE_ID = "now_playing"
    VOLUME_PAGE = "wayaudio"
    POLL_SECONDS = 1.5

    class MediaPlugin(BasePlugin):
        """
        Main plugin class managing DBus connectivity and MPRIS session tracking.
        """

        def on_start(self):
            """
            Initializes state and starts the asynchronous DBus monitoring loop.
            """
            self.local_dbus = None
            self.covers = CoverStore()
            self.main_button = None
            self.calendar = None
            self.page = None
            self.page_visible = False
            self.stopped = False
            # Bus name of each open player -> what it said last
            self.players = {}
            self.main = ""
            self.max_height = int(self.setting(["max_height"]))
            self.init_page()
            self.run_in_async_task(self._init_dbus())
            self.plugins["css_generator"].install_css("main.css")

        def init_page(self) -> None:
            """
            Builds the page and adds it to the clock popover's sidebar. Its
            sidebar button stays hidden until a player is active.
            """
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add Media Player page."
                )
                return
            self.calendar = self.plugins["calendar"]
            self.page = MediaPage(self._on_action, self.gtk_helper.add_cursor_effect)
            scrolled = Gtk.ScrolledWindow()
            scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scrolled.set_propagate_natural_height(True)
            scrolled.set_propagate_natural_width(True)
            scrolled.set_max_content_height(self.max_height)
            scrolled.set_child(self.page)
            actual_icon = self.icon_exist(
                "media-playback-playing-symbolic",
                ["media-playback-playing-symbolic"],
            )
            added = self.calendar.add_page(
                PAGE_ID,
                [actual_icon, "multimedia-player-symbolic"],
                tr("Media Player"),
                scrolled,
                on_show=self._on_page_show,
                on_hide=self._on_page_hide,
            )
            if added:
                self.main_button = self.calendar.pages[PAGE_ID]["button"]
                self.main_button.set_visible(False)

        def _on_page_show(self) -> None:
            self.page_visible = True
            self.run_in_thread(self._read_output)

        def _on_page_hide(self) -> None:
            self.page_visible = False

        def _read_output(self) -> None:
            """
            Thread: the name of the sound output in use.
            """
            name = ""
            if VOLUME_PAGE in self.calendar.pages:
                try:
                    import pulsectl

                    with pulsectl.Pulse("jfshell-media-page") as pulse:
                        default = pulse.server_info().default_sink_name
                        name = pulse.get_sink_by_name(default).description
                except Exception as e:
                    self.logger.error(f"Media page: no sound output: {e}")
            self.schedule_in_gtk_thread(self.page.show_output, name)

        async def _init_dbus(self):
            """
            Asynchronous loop that polls for active MPRIS players and filters invalid metadata.
            """
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            self.local_dbus = DbusHelpers(bus)
            while not self.stopped:
                try:
                    players = await self._read_players()
                    self.schedule_in_gtk_thread(self._show, players)
                except Exception as e:
                    self.logger.error(f"Media page: could not read the players: {e}")
                await self.asyncio.sleep(POLL_SECONDS)

        async def _read_players(self) -> dict:
            """
            The open players with a title and a state.
            """
            players = {}
            for name in await self.local_dbus.get_active_mpris_players():
                data = await self.local_dbus.get_media_metadata(name)
                if not data:
                    continue
                title = (data.get("title") or "").strip()
                status = (data.get("status") or "").strip()
                if not title or title.lower() == "unknown":
                    continue
                if not status or status.lower() == "unknown":
                    continue
                data["title"], data["status"] = title, status
                data["art_url"] = self.covers.address(name, data.get("art_url") or "")
                players[name] = data
            return players

        def _show(self, players: dict) -> None:
            """
            GTK thread: shows the players, and hides the sidebar button without
            any, returning to the calendar if the page was open.
            """
            if self.main_button is None or self.stopped:
                return
            playing_before = [
                name
                for name, data in self.players.items()
                if data["status"] == "Playing"
            ]
            self.main = pick_main(players, self.main, playing_before)
            self.players = players
            self.main_button.set_visible(bool(players))
            if players:
                self.page.show_players(self.main, players)
            elif self.calendar.current_page == PAGE_ID:
                self.calendar.show_page(self.calendar.CALENDAR_PAGE)

        def _on_action(self, action: str, player: str, value) -> None:
            """
            GTK thread: what the user does on the page.
            """
            if action == "output":
                self.calendar.show_page(VOLUME_PAGE)
            elif action == "window":
                self.run_in_async_task(self._go_to_window(player))
            elif action == "show":
                self.main = player
                self.page.show_players(self.main, self.players)
            elif action == "seek":
                track = self.players.get(player, {}).get("track", "")
                self.run_in_async_task(self.local_dbus.seek_to(player, track, *value))
            else:
                self.run_in_async_task(self._control(action, player))

        name_of = staticmethod(player_name)

        def control(self, action: str, player: str) -> None:
            """``play_pause``, ``previous`` or ``next``, from elsewhere in the panel."""
            self.run_in_async_task(self._control(action, player))

        async def _control(self, action: str, player: str) -> None:
            """
            Sends a command and shows the result without waiting for the next poll.
            """
            if action == "start":
                action = "play_pause"
                if self.players.get(player, {}).get("status") != "Playing":
                    # Two players at once is never what "play this" means.
                    for name, data in list(self.players.items()):
                        if name != player and data["status"] == "Playing":
                            await self.local_dbus.player_action(name, "pause")
            await self.local_dbus.player_action(player, action)
            await self.asyncio.sleep(0.25)
            self.schedule_in_gtk_thread(self._show, await self._read_players())

        async def _go_to_window(self, player: str) -> None:
            pid = await self.local_dbus.get_player_pid(player)
            title = self.players.get(player, {}).get("title", "")
            self.schedule_in_gtk_thread(self._focus_window, pid, title, player)

        def _focus_window(self, pid, title: str, player: str) -> None:
            """
            Focuses the window of a player and closes the popover.
            """
            windows = self.ipc.list_windows() or []
            window = pick_window(windows, pid, title, player_name(player))
            if window is None:
                self.logger.info(f"Media page: {player} has no window")
                return
            popover = getattr(self.calendar, "popover_calendar", None)
            if popover:
                popover.popdown()
            self.ipc.set_focus(window["id"])
            self.compositor_helper.move_cursor_middle(window["id"])

        def on_disable(self):
            """
            Stops the polling and takes the page out of the popover.
            """
            self.stopped = True
            self.players = {}
            if self.page is not None:
                self.page.close()
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)
            self.main_button = None

    return MediaPlugin
