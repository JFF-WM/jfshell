from src.shared.i18n import tr




def get_plugin_metadata(_):
    about = (
        "A plugin that provides a dashboard for managing Bluetooth devices.",
        "It shows where the sound of the connected device goes and with what quality,",
        "switches headsets between music and calls,",
        "and allows the user to connect, disconnect, pair new devices, forget old ones",
        "and switch the adapter on or off.",
        "Shown as a page of the clock popover, with its own icon in the sidebar.",
    )

    return {
        "id": "org.jfshell.plugin.bluetooth",
        "name": "Bluetooth Manager",
        "version": "2.0.0",
        "enabled": True,
        "deps": ["css_generator", "calendar"],
        "description": about,
    }


def get_plugin_class():
    import re
    import shutil
    import pulsectl
    from dataclasses import replace
    from typing import Dict, List, Optional, Set
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus
    from src.plugins.core._base import BasePlugin
    from . import _bluetooth_audio as sound
    from ._bluetooth_model import BtAdapter, BtDevice, group_devices, update_seen
    from ._bluez_agent import SHOW
    from ._bluez_client import BluezClient
    from ._view import BluetoothView, Row

    PAGE_ID = "bluetooth"
    SETTINGS_PROGRAM = "gnome-control-center"
    # The sound has no signal to follow here: it is read again while visible.
    AUDIO_SECONDS = 2
    # How long a device gets to bring up its sound before that is a fault.
    SOUND_WAIT_SECONDS = 10

    class Bluetooth(BasePlugin):
        def __init__(self, panel_instance):
            super().__init__(panel_instance)

        def on_start(self):
            """Hook called by BasePlugin after successful initialization."""
            self.calendar = None
            self.page_root = None
            self.page_visible = False
            self.main_icon = self.setting("main_icon")
            self.fallback_main_icons = self.setting(["fallback_main_icons"])
            self.connect_devices = self.setting(["auto_connect"])
            self.scan_on_open = self.setting(["scan_on_open"])
            self.scan_duration = self.setting(["scan_duration"])
            # Model: everything the page shows is derived from this state.
            self.adapter: Optional[BtAdapter] = None
            self.devices: List[BtDevice] = []
            self.seen: Set[str] = set()
            self.busy_path: Optional[str] = None
            self.row_errors: Dict[str, str] = {}
            self.power_error = ""
            self._display_key = None
            self._icon_cache: Dict[str, str] = {}
            self._scan_task = None
            self.refresh_lock = self.asyncio.Lock()
            # Sound of the connected devices by address
            self.audio: Dict[str, sound.Audio] = {}
            self.chosen = ""
            self.silent_since: Dict[str, float] = {}
            self.mic_before_calls = ""
            self._audio_timer = 0
            # Question of a device being paired and where its answer goes
            self.question = None
            self._answer = None
            self._shown_question = None
            self.confirm_forget: Optional[str] = None
            self.view = None
            self.bus = None
            self._bus_lock = self.asyncio.Lock()
            self.client = BluezClient(self._ensure_bus, self.logger)
            self.init_page()
            self.run_in_async_task(self._init_dbus_and_auto_connect())
            self.plugins["css_generator"].install_css("bluetooth.css")

        # ------------------------------------------------------------------ #
        # View construction (runs once)
        # ------------------------------------------------------------------ #

        def init_page(self) -> None:
            """Build the page and add it to the clock popover's sidebar."""
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add Bluetooth page."
                )
                return
            self.calendar = self.plugins["calendar"]
            self.view = BluetoothView(
                on_action=self._on_action,
                add_cursor=self.gtk_helper.add_cursor_effect,
                device_icon=self._device_icon,
                has_settings=shutil.which(SETTINGS_PROGRAM) is not None,
            )
            self.view.show_message("bluetooth-active-symbolic", tr("Loading\u2026"))
            self.page_root = self.view
            actual_icon = self.gtk_helper.icon_exist(
                self.main_icon, self.fallback_main_icons
            )
            self.calendar.add_page(
                PAGE_ID,
                [actual_icon, "bluetooth-active-symbolic"],
                "Bluetooth",
                self.page_root,
                on_show=self.on_page_show,
                on_hide=self.on_page_hide,
            )

        def on_page_show(self) -> None:
            """Draw what is known right away, then refresh and look for devices."""
            self.page_visible = True
            self.seen = set()
            self._render()
            self.run_in_async_task(self._on_show_async())
            if not self._audio_timer:
                self._audio_timer = self.glib.timeout_add_seconds(
                    AUDIO_SECONDS, self._on_audio_tick
                )

        def _on_audio_tick(self) -> bool:
            self.run_in_async_task(self._refresh_audio_async())
            return True

        def _stop_audio_timer(self) -> None:
            if self._audio_timer:
                self.glib.source_remove(self._audio_timer)
                self._audio_timer = 0

        def on_page_hide(self) -> None:
            """The page is no longer visible: stop scanning and close any error."""
            self.page_visible = False
            self.row_errors.clear()
            self.confirm_forget = None
            self._stop_audio_timer()
            self.run_in_async_task(self._stop_scan_async())

        def on_disable(self) -> None:
            """Take the page out of the clock popover."""
            self._stop_audio_timer()
            self.run_in_async_task(self._stop_scan_async())
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)

        # ------------------------------------------------------------------ #
        # D-Bus plumbing and audio routing
        # ------------------------------------------------------------------ #

        async def _ensure_bus(self):
            async with self._bus_lock:
                if self.bus is None:
                    try:
                        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
                    except Exception as e:
                        self.logger.error(f"Failed to connect to System Bus: {e}")
                return self.bus

        async def _init_dbus_and_auto_connect(self):
            if await self._ensure_bus():
                await self.client.watch(self._on_bluez_change)
                await self._auto_connect_devices()

        def _on_bluez_change(self) -> None:
            """BlueZ reported a change: reload while the page is open."""
            if self.page_visible:
                self.run_in_async_task(self._refresh_async())

        def _extract_mac_from_string(self, entry_string):
            """
            Extracts a MAC address (e.g., B4:B7:42:F7:9B:AD) from a string.
            Handles names with underscores (B4_B7_42_F7_9B_AD) too.
            """
            mac_pattern = r"([0-9A-F]{2}[_:]?){5}[0-9A-F]{2}"
            match = re.search(mac_pattern, entry_string, re.IGNORECASE)
            if match:
                mac = match.group(0).replace("_", ":").upper()
                if mac.count(":") == 5:
                    return mac
            return None

        async def _auto_connect_devices(self):
            """Reads config and attempts to connect specified Bluetooth devices."""
            if not self.connect_devices:
                return

            adapter, known_devices = await self.client.get_state()
            if adapter is None or not adapter.powered:
                return
            macs_to_connect = set()
            for entry in self.connect_devices:
                mac = self._extract_mac_from_string(entry)
                if mac:
                    macs_to_connect.add(mac)
                    continue
                for device in known_devices:
                    if device.name == entry:
                        macs_to_connect.add(device.mac)
                        break

            for device in known_devices:
                if device.mac in macs_to_connect and device.paired and not device.connected:
                    await self._connect_with_audio(device)

        async def _with_pulse(self, call, *args):
            """Runs ``call(pulse, *args)`` in a thread; None when it fails."""

            def run():
                with pulsectl.Pulse("jfshell-bluetooth") as pulse:
                    return call(pulse, *args)

            try:
                return await self.asyncio.to_thread(run)
            except Exception as e:
                self.logger.error(f"Bluetooth: sound server: {e}")
                return None

        async def _read_audio(self) -> None:
            macs = [device.mac for device in self.devices if device.connected]
            audio = await self._with_pulse(sound.read_audio, macs) if macs else {}
            if audio is not None:
                self.audio = audio
            for mac, state in self.audio.items():
                if state.is_default:
                    self.chosen = mac
            now = self.time.monotonic()
            self.silent_since = {
                mac: self.silent_since.get(mac, now)
                for mac in macs
                if not self.audio.get(mac, sound.Audio()).sink
            }

        def _is_waiting(self, mac: str) -> bool:
            """The sound of a device is still coming up."""
            since = self.silent_since.get(mac)
            return (
                since is not None and self.time.monotonic() - since < SOUND_WAIT_SECONDS
            )

        async def _wait_for_sound(self, mac: str, mode: str = "") -> bool:
            """Waits until the device has an output, in ``mode`` when it is given."""
            for _ in range(12):
                state = (await self._with_pulse(sound.read_audio, [mac]) or {}).get(mac)
                if state and state.sink and (not mode or state.mode == mode):
                    return True
                await self.asyncio.sleep(0.5)
            return False

        async def _connect_with_audio(self, device: BtDevice):
            """Connects the device and sends the sound to it when it plays sound."""
            ok, message = await self.client.connect(device.path)
            if ok and device.is_audio and await self._wait_for_sound(device.mac):
                if await self._with_pulse(sound.use_here, device.mac):
                    self.chosen = device.mac
                    self.notifier.notify_send(
                        tr("Bluetooth Audio"),
                        tr("Default audio set to {name}", name=device.name),
                        "audio-volume-high-symbolic",
                    )
            return ok, message

        # ------------------------------------------------------------------ #
        # State refresh (runs on the background loop)
        # ------------------------------------------------------------------ #

        def _push_render(self) -> None:
            """Ask the GTK thread to redraw from the current state."""
            self.schedule_in_gtk_thread(self._render)

        @staticmethod
        def _key_of(adapter, devices):
            """What the page displays; signal strength is left out on purpose."""
            return adapter, tuple(replace(d, rssi=None) for d in devices)

        def _redraw_if_changed(self) -> None:
            key = self._key_of(self.adapter, self.devices) + (
                frozenset(self.seen),
                tuple(sorted(self.audio.items())),
                tuple(mac for mac in self.silent_since if self._is_waiting(mac)),
            )
            if key != self._display_key:
                self._display_key = key
                self._push_render()

        async def _refresh_audio_async(self) -> None:
            """Reads only the sound again."""
            if self.refresh_lock.locked():
                return
            async with self.refresh_lock:
                await self._read_audio()
                self._redraw_if_changed()

        async def _refresh_async(self) -> None:
            """Reload the adapter and devices; redraw only when something shown changed."""
            async with self.refresh_lock:
                adapter, devices = await self.client.get_state()
                self.adapter = adapter
                self.devices = devices
                discovering = bool(adapter and adapter.discovering)
                self.seen = update_seen(self.seen, devices, discovering)
                await self._read_audio()
                self._redraw_if_changed()

        async def _on_show_async(self) -> None:
            await self._refresh_async()
            if self.scan_on_open and self.adapter and self.adapter.powered:
                await self._start_scan_async()

        async def _start_scan_async(self) -> None:
            """Scan for new devices; the scan stops by itself after a while."""
            if not self.adapter or not self.adapter.powered:
                return
            ok, message = await self.client.start_discovery(self.adapter.path)
            if not ok:
                self.logger.error(f"Bluetooth scan failed: {message}")
                return
            if self._scan_task:
                self._scan_task.cancel()
            self._scan_task = self.asyncio.create_task(self._auto_stop_scan_async())
            self._display_key = None
            await self._refresh_async()

        async def _auto_stop_scan_async(self) -> None:
            try:
                await self.asyncio.sleep(self.scan_duration)
            except self.asyncio.CancelledError:
                return
            self._scan_task = None
            if self.adapter:
                await self.client.stop_discovery(self.adapter.path)
            self._display_key = None
            await self._refresh_async()

        async def _stop_scan_async(self) -> None:
            """Stop a scan this plugin started."""
            if self._scan_task:
                self._scan_task.cancel()
                self._scan_task = None
                if self.adapter:
                    await self.client.stop_discovery(self.adapter.path)

        # ------------------------------------------------------------------ #
        # Rendering (runs on the GTK thread)
        # ------------------------------------------------------------------ #

        def _render(self) -> bool:
            """Redraw the page from the current state."""
            adapter = self.adapter
            powered = bool(adapter and adapter.powered)
            scanning = bool(adapter and adapter.discovering and self._scan_task)
            self.view.show_header(adapter is not None, powered, scanning)
            if adapter is None:
                self.view.show_message(
                    "bluetooth-disabled-symbolic", tr("No Bluetooth adapter found")
                )
                return False
            if not powered:
                self.view.show_message(
                    "bluetooth-disabled-symbolic",
                    self.power_error or tr("Bluetooth is off"),
                )
                return False
            if self._is_typing():
                return False  # a new row would lose what the user is typing
            self._shown_question = self.question

            asked = [d for d in self.devices if self.question and d.path == self.busy_path]
            shown = sound.pick_shown(self.devices, self.audio, self.chosen)
            report, state = None, sound.Audio()
            if shown is not None and not asked:
                state = self.audio.get(shown.mac, state)
                busy = self.busy_path == shown.path
                report = sound.diagnose(
                    shown.name,
                    state,
                    shown.battery,
                    self._device_icon(shown.icon),
                    waiting=busy or self._is_waiting(shown.mac),
                )
            self.view.show_path(shown, report, state, self.busy_path is not None)

            connected, paired, available = group_devices(self.devices, self.seen)
            if not (connected or paired or available or scanning):
                self.view.show_message(
                    "bluetooth-active-symbolic", tr("No devices yet. Add one with +")
                )
                return False

            def row(device: BtDevice) -> Row:
                own = self.audio.get(device.mac)
                return Row(
                    busy=self.busy_path == device.path,
                    error=self.row_errors.get(device.path, ""),
                    confirm_forget=self.confirm_forget == device.path,
                    question=self.question if device in asked else None,
                    can_play=bool(
                        own and own.sink and not own.is_default and device != shown
                    ),
                )

            groups = [
                (tr("Your devices"), connected + paired),
                (tr("Nearby"), available),
            ]
            if asked:
                groups = [(tr("Pairing"), asked)]  # the code is all that matters now
            elif scanning:
                groups.reverse()
            self.view.show_devices(
                groups,
                row,
                locked=self.busy_path is not None,
                adding=scanning,
            )
            return False

        def _is_typing(self) -> bool:
            """The user is typing the code of a device."""
            asked = self.question
            return (
                asked is not None
                and asked.kind == "enter"
                and asked is self._shown_question
            )

        def _device_icon(self, icon: str) -> str:
            """Symbolic icon for a BlueZ icon name, with a generic fallback."""
            if icon not in self._icon_cache:
                self._icon_cache[icon] = self.gtk_helper.icon_exist(
                    f"{icon}-symbolic" if icon else "bluetooth-symbolic",
                    [icon, "bluetooth-symbolic"] if icon else [],
                )
            return self._icon_cache[icon]

        # ------------------------------------------------------------------ #
        # Event handlers (GTK thread)
        # ------------------------------------------------------------------ #

        def _on_action(self, name: str, device, value) -> None:
            """One place for what the user does on the page."""
            page = {
                "scan": self._on_scan_clicked,
                "settings": lambda: self.run_in_async_task(self._open_settings_async()),
            }
            if name in page:
                page[name]()
            elif name == "power":
                self._on_power_switch(value)
            elif name == "answer":
                self._on_answer(value)
            elif name in ("forget", "forget-cancel"):
                self.confirm_forget = device.path if name == "forget" else None
                self._render()
            elif self._begin(device):
                tasks = {
                    "connect": self._connect_async,
                    "pair": self._pair_async,
                    "disconnect": self._disconnect_async,
                    "forget-yes": self._forget_async,
                    sound.USE_HERE: self._use_async,
                    sound.UNMUTE: self._unmute_async,
                    sound.RECONNECT: self._reconnect_async,
                }
                if name == "mode":
                    self.run_in_async_task(self._mode_async(device, value))
                else:
                    self.run_in_async_task(tasks[name](device))

        def _begin(self, device: BtDevice) -> bool:
            """Mark a device busy and redraw; False when something else is running."""
            if self.busy_path is not None:
                return False
            self.busy_path = device.path
            self.row_errors.pop(device.path, None)
            self.confirm_forget = None
            self._render()
            return True

        async def _finish(self, device: BtDevice, ok: bool, message: str) -> None:
            """Clear the busy state, show a failure on the row, then reload."""
            self.busy_path = None
            self.question = self._answer = None
            if not ok:
                self.row_errors[device.path] = message
            self._display_key = None
            await self._refresh_async()

        async def _connect_async(self, device: BtDevice) -> None:
            ok, message = await self._connect_with_audio(device)
            await self._finish(device, ok, message)

        async def _pair_async(self, device: BtDevice) -> None:
            ok, message = await self.client.pair(device.path, self._ask)
            if ok:
                self.question = None
                self._push_render()
                ok, message = await self._connect_with_audio(device)
            await self._finish(device, ok, message)

        async def _ask(self, question):
            """Shows a question of the pairing on the device's row and waits for the
            answer. None withdraws the one on screen."""
            if self._answer is not None and not self._answer.done():
                self._answer.set_result(None)
            self.question, self._answer = question, None
            if question is None:
                self._push_render()
                return None
            if question.kind == SHOW:
                self._push_render()
                return True
            self._answer = answer = self.asyncio.get_running_loop().create_future()
            self._push_render()
            return await answer

        def _on_answer(self, value) -> None:
            """GTK thread: hands the answer to the pairing that waits for it."""
            answer = self._answer
            self.question = None
            self._render()
            if answer is None:
                return

            def settle() -> None:
                if not answer.done():
                    answer.set_result(value or None)

            answer.get_loop().call_soon_threadsafe(settle)

        async def _disconnect_async(self, device: BtDevice) -> None:
            ok, message = await self.client.disconnect(device.path)
            await self._finish(device, ok, message)

        async def _forget_async(self, device: BtDevice) -> None:
            ok, message = await self.client.remove(self.adapter.path, device.path)
            await self._finish(device, ok, message)

        async def _use_async(self, device: BtDevice) -> None:
            ok = bool(await self._with_pulse(sound.use_here, device.mac))
            await self._finish(device, ok, tr("Could not send the sound there"))

        async def _unmute_async(self, device: BtDevice) -> None:
            ok = bool(await self._with_pulse(sound.unmute, device.mac))
            await self._finish(device, ok, tr("Could not turn the sound on"))

        async def _reconnect_async(self, device: BtDevice) -> None:
            ok, message = await self.client.disconnect(device.path)
            if ok:
                await self.asyncio.sleep(1)
                ok, message = await self._connect_with_audio(device)
            await self._finish(device, ok, message)

        async def _mode_async(self, device: BtDevice, mode: str) -> None:
            """Switches a headset between music and calls."""
            before = self.audio.get(device.mac, sound.Audio())
            if before.mode == mode:
                await self._finish(device, True, "")
                return
            if mode == sound.CALLS:
                self.mic_before_calls = await self._with_pulse(sound.default_mic) or ""
            ok = bool(await self._with_pulse(sound.set_mode, device.mac, mode))
            ok = ok and await self._wait_for_sound(device.mac, mode)
            if ok:
                # The switch replaces the output, so it is picked again.
                if before.is_default:
                    await self._with_pulse(sound.use_here, device.mac)
                if mode == sound.MUSIC and self.mic_before_calls:
                    await self._with_pulse(sound.restore_mic, self.mic_before_calls)
            await self._finish(device, ok, tr("Could not change the mode"))

        def _on_scan_clicked(self) -> None:
            if self._scan_task:
                self.run_in_async_task(self._stop_scan_and_refresh_async())
            else:
                self.run_in_async_task(self._start_scan_async())

        async def _stop_scan_and_refresh_async(self) -> None:
            await self._stop_scan_async()
            self._display_key = None
            await self._refresh_async()

        def _on_power_switch(self, state: bool) -> None:
            """Switch the adapter on or off and show the new state immediately."""
            if self.adapter is None:
                return
            self.power_error = ""
            self.adapter = replace(self.adapter, powered=state, discovering=False)
            self._render()
            self.run_in_async_task(self._set_power_async(state))

        async def _set_power_async(self, powered: bool) -> None:
            if not self.adapter:
                return
            ok, message = await self.client.set_powered(self.adapter.path, powered)
            self.power_error = "" if ok else message
            self._display_key = None
            await self._refresh_async()
            if ok and powered and self.scan_on_open and self.page_visible:
                await self._start_scan_async()

        async def _open_settings_async(self) -> None:
            """Launches the Control Center on its Bluetooth page."""
            try:
                env = self.os.environ.copy()
                env["XDG_CURRENT_DESKTOP"] = "GNOME"
                await self.asyncio.create_subprocess_exec(
                    SETTINGS_PROGRAM, "bluetooth", env=env
                )
            except Exception as e:
                self.logger.error(f"Failed to launch config tool: {e}")

    return Bluetooth
