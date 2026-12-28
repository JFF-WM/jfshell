from src.shared.i18n import tr




def get_plugin_metadata(panel):
    """
    Define the plugin's properties, dependencies, and panel placement.
    """
    id = "org.jfshell.plugin.jfremote"
    default_container = "top-panel-systray"

    container, id = panel.config_handler.get_plugin_container(default_container, id)

    return {
        "id": id,
        "name": "JFRemote",
        "version": "3.0.0",
        "enabled": True,
        "container": container,
        "deps": ["css_generator"],
        "hidden": True,
        "description": "Your phone as a remote: starts jfremote, pairs phones, and says what each one may see and do.",
    }


def get_plugin_class():
    """
    Returns the main plugin class. All necessary imports are deferred here.
    """
    import dataclasses
    import json
    import os
    from pathlib import Path
    from urllib.parse import quote

    from gi.repository import Gdk

    from src.plugins.core._base import BasePlugin
    from src.shared.backdrop import create_backdrop
    from src.shared.layer_keyboard import take_keyboard

    from . import _model as model
    from ._client import AdminClient
    from ._firewall import Reader, as_network
    from ._server import (
        START_SECONDS,
        UNIT,
        Server,
        child_env,
        find_command,
        read_service,
        systemctl,
    )
    from ._view import RemoteView

    STATES = ("online", "active", "paused", "offline")

    class JFRemotePlugin(BasePlugin):
        """The panel button and window of jfremote, over its local admin API."""

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            state_dir = (
                self.setting(["state_dir"])
                or os.environ.get("JFREMOTE_STATE_DIR")
                or "~/.local/share/jfremote"
            )
            self.state_dir = Path(str(state_dir).strip()).expanduser()
            self.client = AdminClient(self.state_dir)
            self.server = Server(self.state_dir, self.get_cache_path("jfremote.log"))
            self.state = model.State()
            self.firewall = Reader(Path(self.get_cache_path("jfremote-ufw.json")))
            self._asking = False

            self.dialog = None
            self.backdrop = None
            self.view = None
            self._poll_source = None
            self._pair_source = None
            self._starting_left = 0
            # Turned on with the panel, or found running when it started
            self._start_tried = False
            self._service_waits = 0
            self._fetching = False
            # Asked for while a fetch or a change was on its way
            self._fetch_again = False
            self._changes = 0
            self._ipc_registered = False

            self.button = self.gtk.Button.new()
            self.button.add_css_class("panel-button")
            self.button.set_tooltip_text("JFRemote")
            self.button.connect("clicked", self.toggle_dialog)
            self.gtk_helper.add_cursor_effect(self.button)
            self.default_icon = self.setting(
                ["main_icon"], None
            ) or self.gtk_helper.icon_exist("phone-symbolic")
            box = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 4)
            box.set_halign(self.gtk.Align.CENTER)
            box.set_valign(self.gtk.Align.CENTER)
            self.panel_icon = self.gtk.Image.new_from_icon_name(self.default_icon)
            self.panel_icon.set_pixel_size(18)
            self.mode_badge = self.gtk.Label.new("")
            self.mode_badge.add_css_class("jfremote-mode-badge")
            self.mode_badge.set_visible(False)
            box.append(self.panel_icon)
            box.append(self.mode_badge)
            self.button.set_child(box)

            self.main_widget = (self.button, "append")

        # Lifecycle

        def on_start(self):
            self.plugins["css_generator"].install_css("jfremote.css")

        def on_enable(self):
            self._register_ipc()
            self._set_clients(self._read_clients_file(), notify=False)
            self.refresh()
            self._restart_poll()

        def on_disable(self):
            self._unregister_ipc()
            for name in ("_poll_source", "_pair_source"):
                self._stop_timer(name)
            for name in ("dialog", "backdrop"):
                window = getattr(self, name)
                if window is not None:
                    window.destroy()
                    setattr(self, name, None)
            self.view = None

        def _stop_timer(self, name):
            source = getattr(self, name)
            if source is not None:
                self.glib.source_remove(source)
                setattr(self, name, None)

        def _restart_poll(self):
            """Always while the window is open or jfremote is starting."""
            self._stop_timer("_poll_source")
            seconds = self.setting(["refresh_interval"])
            if self._starting_left or self.state.starting:
                seconds = 1
            elif self._visible():
                seconds = seconds if seconds > 0 else 3
            if seconds > 0:
                self._poll_source = self.glib.timeout_add_seconds(seconds, self._poll)

        def _poll(self):
            self.refresh()
            return True

        # Window

        def _visible(self):
            return self.dialog is not None and self.dialog.get_visible()

        def toggle_dialog(self, *_):
            if self._visible():
                self.close_dialog()
            else:
                self.open_dialog()

        def open_dialog(self):
            if self.dialog is None:
                self._build_dialog()
            self.state.places = self._places()
            self._look_for_command()
            self.view.redraw()
            self.backdrop.set_visible(True)
            self.dialog.present()
            self.refresh()
            self._restart_poll()

        def close_dialog(self, *_):
            if self.dialog is None:
                return True
            self.view.back_out()
            self.dialog.set_visible(False)
            self.backdrop.set_visible(False)
            self._restart_poll()
            return True

        def _build_dialog(self):
            window = self.gtk.Window()
            window.set_title("JFRemote")
            window.add_css_class("jfremote-window")
            # The theme's opaque ground would show behind the round corners.
            window.remove_css_class("background")
            window.set_default_size(
                self.setting(["dialog_width"]), self.setting(["dialog_height"])
            )

            # No anchor: layer-shell centers the surface on the output.
            shell = self.layer_shell
            shell.init_for_window(window)
            shell.set_namespace(window, "JFShell-JFRemote")
            # Above the backdrop, however late that one is mapped again.
            shell.set_layer(window, shell.Layer.OVERLAY)
            take_keyboard(shell, window)

            window.connect("close-request", self.close_dialog)
            keys = self.gtk.EventControllerKey()
            keys.set_propagation_phase(self.gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", self._on_key)
            window.add_controller(keys)

            self.view = RemoteView(self)
            window.set_child(self.view)
            self.dialog = window
            self.backdrop = create_backdrop(
                shell,
                "JFShell-JFRemote-Backdrop",
                "jfremote-backdrop",
                self.close_dialog,
            )

        def _on_key(self, _controller, key, _code, _modifiers):
            if key != Gdk.KEY_Escape:
                return False
            if not self.view.back_out():
                self.close_dialog()
            return True

        def redraw(self, forget=False):
            if self.view is not None:
                self.view.redraw(forget)

        def _say(self, text, failed=False):
            """In the window when it is open, else as a notification."""
            if self._visible():
                self.view.say(text)
            else:
                self.notify_send(
                    title="JFRemote",
                    message=text,
                    icon="dialog-error-symbolic" if failed else self.default_icon,
                )

        def copy(self, text, done):
            if text:
                Gdk.Display.get_default().get_clipboard().set(text)
                self._say(done)

        def _places(self):
            try:
                return list(self.ipc.list_outputs() or [])
            except Exception as error:
                self.logger.warning(f"JFRemote: no monitor layout: {error}")
                return []

        # Phones connected now, pushed by jfremote

        def _register_ipc(self):
            server = getattr(self, "ipc_server", None)
            if not self._ipc_registered and hasattr(server, "register_command"):
                server.register_command("jfremote_client_update", self._on_ipc)
                self._ipc_registered = True

        def _unregister_ipc(self):
            server = getattr(self, "ipc_server", None)
            if self._ipc_registered and hasattr(server, "unregister_command"):
                try:
                    server.unregister_command("jfremote_client_update")
                except Exception as error:
                    self.logger.debug(f"JFRemote: {error}")
            self._ipc_registered = False

        def _on_ipc(self, args=None, **kwargs):
            if isinstance(args, list):
                args = args[0] if args else None
            found = args if isinstance(args, dict) else kwargs
            clients = model.parse_clients(found.get("clients"))
            self.schedule_in_gtk_thread(self._set_clients, clients, True)
            return {"status": "ok", "command": "jfremote_client_update"}

        def _read_clients_file(self):
            runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
            try:
                data = json.loads((runtime / "jfremote_clients.json").read_text("utf-8"))
                return model.parse_clients(data["clients"])
            except (OSError, ValueError, KeyError, TypeError):
                return []

        def _set_clients(self, clients, notify):
            before = {c.client_id: c for c in self.state.clients}
            after = {c.client_id: c for c in clients}
            if notify and self.setting(["notifications", "on_connect"]):
                for client in after.values():
                    if client.client_id not in before:
                        self.notify_send(
                            title=tr("Phone Connected"),
                            message=f"{client.name} "
                            f"({model.transport_label(client.transport)})",
                            icon=self._icon_of(client),
                        )
                for client in before.values():
                    if client.client_id not in after:
                        self.notify_send(
                            title=tr("Phone Disconnected"),
                            message=client.name,
                            icon=self.default_icon,
                        )
            self.state.clients = clients
            self._update_button()
            if self._visible():
                self.view.update(self.state)

        def _icon_of(self, client):
            if client.transport == "bluetooth":
                return self.gtk_helper.icon_exist("bluetooth-active-symbolic")
            return self.default_icon

        def _update_button(self):
            clients = self.state.clients
            first = clients[0] if clients else None
            self.panel_icon.set_from_icon_name(
                self._icon_of(first) if first else self.default_icon
            )
            words = model.mode_label(first.mode) if first else ""
            if len(clients) > 1:
                words += f" (+{len(clients) - 1})"
            self.mode_badge.set_text(words)
            self.mode_badge.set_visible(bool(words))

            state = self.state
            if not state.online:
                name, about = "offline", "off"
            elif state.paused:
                name, about = "paused", "paused"
            elif first:
                name, about = "active", f"{first.name}, {model.mode_label(first.mode)}"
            else:
                name = "active" if state.sessions else "online"
                about = tr("no phone connected")
            for other in STATES:
                if other != name:
                    self.button.remove_css_class(f"jfremote-{other}")
            self.button.add_css_class(f"jfremote-{name}")
            self.button.set_tooltip_text(f"JFRemote: {about}")

        # Reading jfremote's state

        def refresh(self):
            if self._fetching or self._changes:
                self._fetch_again = True
                return
            self._fetching = True
            self._fetch_again = False
            self.run_in_thread(self._fetch, self._visible())

        def _fetch(self, full):
            self.server.ended()
            found = {}
            try:
                ok, status = self.client.get("/api/status")
                found = {"online": ok, "error": "" if ok else str(status)}
                if ok:
                    found["status"] = status
                    found["paused"] = bool(status.get("paused"))
                    found["now"] = float(status.get("now") or 0)
                    found["sessions"] = model.parse_sessions(status)
                if ok and full:
                    found.update(self._fetch_rest())
                if not ok:
                    found["service"] = read_service()
                clients = self._read_clients_file() if ok else []
            except Exception as error:
                self.logger.error(f"JFRemote: {error}")
                found, clients = {"online": False, "error": str(error)}, []
            self.schedule_in_gtk_thread(self._fetched, found, clients)

        def _fetch_rest(self):
            """What only the open window shows. A list that fails stays as it was."""
            found = {}
            for path, name, parse in (
                ("/api/devices", "devices", model.parse_devices),
                (
                    "/api/monitors",
                    "monitors",
                    lambda r: model.parse_screens(r, "monitors"),
                ),
                ("/api/outputs", "outputs", lambda r: model.parse_screens(r, "outputs")),
                ("/api/scripts", "scripts", model.parse_scripts),
                ("/api/log", "log", lambda r: [str(x) for x in r.get("lines") or []]),
            ):
                ok, reply = self.client.get(path)
                if ok:
                    found[name] = parse(reply)
            if not self._asking:
                found["firewall"] = self.firewall.read()
            found["loaded"] = self.state.loaded or "devices" in found
            return found

        def _fetched(self, found, clients):
            self._fetching = False
            if self._changes:
                # Read before the change: showing it would flip the switch back.
                self._fetch_again = True
                return
            was_online, was_starting = self.state.online, self.state.starting
            self.state = dataclasses.replace(self.state, **found)
            if self.state.online:
                self._starting_left, self.state.starting = 0, False
                self._service_waits = 0
                self._start_tried = True
                if not was_online:
                    self._restart_poll()
            else:
                self.state.sessions = []
                self._look_for_command()
                if self.state.service:
                    self._service_off(self.state.service)
                else:
                    self._still_off()
                if self.state.starting != was_starting:
                    self._restart_poll()
            self._set_clients(clients, notify=self.state.online)
            if self._fetch_again:
                self.refresh()

        # Changing it

        def _change(self, path, payload=None, done=None, then=None):
            self._changes += 1

            def work():
                ok, reply = self.client.post(path, payload)
                self.schedule_in_gtk_thread(finish, ok, reply)

            def finish(ok, reply):
                self._changes -= 1
                if not ok:
                    self._say(str(reply) or tr("jfremote is not running"), failed=True)
                    self.redraw(forget=True)
                elif done:
                    self._say(done)
                if ok and then:
                    then(reply)
                self.refresh()

            self.run_in_thread(work)

        def _change_phone(self, phone_id, what, payload=None, **after):
            self._change(f"/api/devices/{quote(phone_id, safe='')}/{what}", payload, **after)

        def _set_phone(self, phone_id, **values):
            """Shows a change at once; jfremote's answer follows."""
            for phone in self.state.devices:
                if phone.device_id == phone_id:
                    for name, value in values.items():
                        setattr(phone, name, value)
            # Later: the switch that was clicked is drawn anew.
            self.glib.idle_add(lambda: (self.redraw(), False)[1])

        def set_screens(self, phone_id, rules):
            self._set_phone(phone_id, allowed_outputs=list(rules))
            self._change_phone(phone_id, "outputs", {"outputs": list(rules)})

        def set_access(self, phone_id, control):
            level = "control" if control else "view"
            self._set_phone(phone_id, permissions=level)
            self._change_phone(phone_id, "access", {"level": level})

        def set_menu(self, phone_id, allowed):
            self._set_phone(phone_id, menu=allowed)
            self._change_phone(phone_id, "menu", {"allowed": allowed})

        def rename(self, phone_id, name):
            self._set_phone(phone_id, name=name)
            self._change_phone(phone_id, "rename", {"name": name})

        def disconnect_phone(self, phone_id):
            self._change_phone(phone_id, "kick")

        def remove_phone(self, phone_id):
            self._change_phone(phone_id, "revoke", done=tr("Phone removed"))

        def stop_stream(self, session_id):
            self._change(f"/api/sessions/{quote(session_id, safe='')}/kick")

        def disconnect_all(self):
            self._change("/api/sessions/kick-all")

        def toggle_pause(self):
            self._change("/api/pause", {"paused": not self.state.paused})

        def restore_desktop(self):
            self._change("/api/restore", done=tr("The desktop is back"))

        def set_cursor_size(self, size):
            self._change("/api/settings/cursor-size", {"size": size})

        def set_monitor(self, name, on):
            self._change(f"/api/monitors/{quote(name, safe='')}/{'on' if on else 'off'}")

        def run_script(self, filename, words):
            self._change(
                f"/api/scripts/{quote(filename, safe='')}/run",
                done=tr("Started: {words}", words=words),
            )

        def set_private(self, pattern, private):
            self._change(
                "/api/private-apps",
                {"action": "add" if private else "remove", "pattern": pattern},
            )

        def set_networks(self, networks):
            self.state.status["networks"] = list(networks)
            self.glib.idle_add(lambda: (self.redraw(), False)[1])
            self._change("/api/networks", {"networks": list(networks)})

        def add_network(self, text):
            network = as_network(text)
            if network is None:
                self._say(tr("Write a network like 192.168.1.0/24"), failed=True)
                return
            networks = self.state.status.get("networks") or []
            if network not in networks:
                self.set_networks([*networks, network])

        def change_firewall(self, changes):
            """With the password. Without changes it only reads the rules.

            The window makes room for the password dialog: it is above every
            other one, and that one would open behind it.
            """
            if self._asking:
                self._say(tr("Another window is asking for your password"))
                return
            self._asking = True
            self.close_dialog()
            port = int(self.state.status.get("port") or 5000)

            def work():
                try:
                    found, error = self.firewall.ask(port, changes)
                except Exception as problem:
                    found, error = None, str(problem)
                self.schedule_in_gtk_thread(finish, found, error)

            def finish(found, error):
                self._asking = False
                if found is not None:
                    self.state.firewall = found
                if self.view is None:  # turned off meanwhile
                    return
                if not self._visible():
                    self.open_dialog()
                self.view.show_page("network")
                if error:
                    self._say(error, failed=True)

            self.run_in_thread(work)

        def unblock(self, address):
            self._change("/api/lockouts/clear", {"ip": address} if address else {})

        # Pairing

        def start_pairing(self, view_only, browser):
            self._stop_timer("_pair_source")
            # all a browser can do is open what is in the menu
            payload = {"view_only": view_only, "menu": browser}
            host = str(self.setting(["pair_host"]) or "").strip()
            if host:
                payload["host"] = host

            def work():
                ok, reply = self.client.post("/api/pair", payload)
                self.schedule_in_gtk_thread(
                    self._pairing_opened, (view_only, browser), ok, reply
                )

            self.run_in_thread(work)

        def _pairing_opened(self, choice, ok, reply):
            pair = self.view.pair if self.view is not None else None
            if pair is None or pair.stage != pair.WAITING or pair.choice != choice:
                # Left the page, or chose the other kind and asked again
                if ok and (pair is None or pair.stage == pair.INTRO):
                    self.cancel_pairing(always=True)
                return
            if not ok:
                pair.fail(str(reply) or tr("jfremote is not running"))
                return
            pair.show_code(reply)
            self._stop_timer("_pair_source")
            self._pair_source = self.glib.timeout_add_seconds(1, self._pair_tick)

        def _pair_tick(self):
            self.view.pair.tick()
            self.run_in_thread(self._ask_pairing)
            return True

        def _ask_pairing(self):
            ok, reply = self.client.get("/api/pair")
            if ok:
                self.schedule_in_gtk_thread(self._pairing_state, reply)

        def _pairing_state(self, reply):
            state = reply.get("state")
            pair = self.view.pair if self.view is not None else None
            if self._pair_source is None or state in (None, "open"):
                return
            if pair is None or pair.stage != pair.CODE:
                return
            self._stop_timer("_pair_source")
            if state != "paired":
                pair.show_stage(pair.EXPIRED)
                return
            pair.show_stage(pair.INTRO)
            phones = model.parse_devices({"devices": [reply.get("device") or {}]})
            known = {d.device_id for d in self.state.devices}
            self.state.devices += [p for p in phones if p.device_id not in known]
            self.view.show_phone(phones[0].device_id)
            if pair.browser:
                if not phones[0].menu:  # an older jfremote
                    self.set_menu(phones[0].device_id, True)
                self._say(tr("{name} is paired. Go on there.", name=phones[0].name))
                self.refresh()
                return
            self._say(
                tr(
                    "{name} is paired. Choose the screens it may see.",
                    name=phones[0].name,
                )
            )
            self.refresh()

        def cancel_pairing(self, always=False):
            if self._pair_source is None and not always:
                return
            self._stop_timer("_pair_source")
            self.run_in_thread(self.client.post, "/api/pair/cancel")

        # Turning jfremote on and off

        def _command(self, setting=None):
            if setting is None:
                setting = str(self.setting(["start_command"]) or "")
            path = child_env(os.environ)["PATH"]
            return find_command(setting, Path.home(), path)

        def _look_for_command(self):
            service = self.state.service
            self.state.found = bool(service) or self._command() is not None
            self.state.start_with_panel = (
                service.enabled if service else self.setting(["start_with_panel"])
            )

        def set_command(self, text):
            if self._command(text) is None:
                self.state.error = tr("Nothing to start at {words}", words=text)
            else:
                self.set_plugin_setting(["start_command"], text)
                self.state.found, self.state.error = True, ""
            self.redraw(forget=True)

        def _systemctl(self, *words):
            def work():
                ok, said = systemctl(*words)
                self.schedule_in_gtk_thread(finish, ok, said)

            def finish(ok, said):
                if not ok:
                    self._starting_left, self.state.starting = 0, False
                    self._say(said, failed=True)
                self.refresh()

            self.run_in_thread(work)

        def set_start_with_panel(self, on):
            if self.state.service:
                self._systemctl("enable" if on else "disable", UNIT)
                return
            self.set_plugin_setting(["start_with_panel"], on)
            self.state.start_with_panel = on

        def turn_on(self):
            if self.state.service:
                self.state.error, self.state.starting = "", True
                self._starting_left, self._service_waits = START_SECONDS, 0
                self._restart_poll()
                self.redraw()
                # It waits for jff first, that can take a while. One that runs
                # and does not answer is started anew.
                self._systemctl("restart", "--no-block", UNIT)
                return
            command = self._command()
            error = self.server.start(command) if command else None
            if command is None:
                self.state.found = False
            elif error:
                self.state.error = error
            else:
                self.state.error, self.state.starting = "", True
                self._starting_left = START_SECONDS
                self._restart_poll()
            self.redraw()

        def turn_off(self):
            def work():
                service = read_service()
                if service and service.on:
                    # Ended any other way, systemd starts it again
                    stopped = systemctl("stop", "--no-block", UNIT)[0]
                else:
                    stopped = self.server.stop()
                self.schedule_in_gtk_thread(self._turned_off, stopped)

            self.run_in_thread(work)

        def _turned_off(self, stopped):
            if not stopped:
                self._say(tr("jfremote did not take the request to stop"), failed=True)
                return
            self._say(tr("Turning off"))
            self.glib.timeout_add(700, lambda: (self.refresh(), False)[1])

        def _service_off(self, service):
            """systemd runs jfremote: never start another one next to it."""
            self._start_tried = True
            asked = self._starting_left > 0
            self._starting_left = max(0, self._starting_left - 1)
            active = service.state == "active"
            self._service_waits = self._service_waits + 1 if active else 0
            state = self.state
            state.starting = service.is_starting(asked, self._service_waits)
            if state.starting:
                state.error = ""
            elif active:
                state.error = tr(
                    "jfremote is running, but its admin page does not answer. "
                    "Turning it on starts it again."
                )
            elif service.state == "failed":
                state.error = service.said or tr("jfremote stopped right away")

        def _still_off(self):
            """jfremote does not answer: is it starting, did it fail to?"""
            if self._starting_left:
                self._starting_left -= 1
                if self.server.ended():
                    self.state.error = self.server.last_words() or tr(
                        "jfremote stopped right away"
                    )
                elif self._starting_left:
                    self.state.error = ""
                    return
                else:
                    self.state.error = self.state.error or (
                        tr(
                            "jfremote is running, but its admin page does not answer. "
                            "admin_port = 0 in its config turns that page off."
                        )
                    )
                self._starting_left, self.state.starting = 0, False
                self._restart_poll()
                if not self._visible():
                    self._say(
                        tr("Could not turn on: {error}", error=self.state.error),
                        failed=True,
                    )
            elif not self._start_tried and self.setting(["start_with_panel"]):
                self.turn_on()
            self._start_tried = True

    return JFRemotePlugin
