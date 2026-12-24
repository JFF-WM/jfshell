import logging
import os
import socket
import json
import time
import typing
from typing import (
    Any,
    Callable,
    Iterator,
    Sequence,
    Type,
    TypeAlias,
    Union,
    Optional,
    List,
    Dict,
    get_origin,
    get_args,
)
from functools import wraps

logger = logging.getLogger(__name__)

TypeInput: TypeAlias = Type | list[Type] | tuple[Type, ...]


def _jff_socket_path() -> Optional[str]:
    p = os.getenv("JFF_SOCKET")
    if p:
        return p
    d = os.getenv("XDG_RUNTIME_DIR") or "/tmp"
    try:
        for name in sorted(os.listdir(d)):
            if name.startswith("jff.") and name.endswith(".sock"):
                cand = os.path.join(d, name)
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.connect(cand)
                    s.close()
                    return cand
                except OSError:
                    continue
    except OSError:
        pass
    return None


def jff_msg(cmd: str, timeout: float = 2.0) -> dict:
    path = _jff_socket_path()
    if not path:
        raise ConnectionRefusedError("no running jff found")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall(cmd.encode() + b"\n")
        s.shutdown(socket.SHUT_WR)
        buf = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.decode() or "{}")
    finally:
        s.close()


def jff_snapshot(groups: Sequence[str] = (), timeout: float = 2.0) -> dict:
    """Return the ``snapshot`` event jff sends first on ``watch [GROUP...]``.

    One-shot commands (``status``, ``windows``...) don't report outputs, layers or
    the overview, the watch snapshot does. The connection is closed right after
    the first line, so nothing keeps streaming.
    """
    path = _jff_socket_path()
    if not path:
        raise ConnectionRefusedError("no running jff found")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        # No shutdown(SHUT_WR) here: EOF from the client ends a watch.
        s.sendall((" ".join(["watch", *groups]) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode() or "{}")
    finally:
        s.close()


def jff_watch(
    groups: Sequence[str] = (), timeout: float = 1.0
) -> Iterator[Optional[dict]]:
    """Stream jff's ``watch [GROUP...]`` events, one parsed dict per line.

    The first event is the ``snapshot``. ``None`` is yielded whenever nothing
    arrived for ``timeout`` seconds so the caller can check whether to stop.
    Raises ``ConnectionError``/``OSError`` when jff goes away.
    """
    path = _jff_socket_path()
    if not path:
        raise ConnectionRefusedError("no running jff found")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((" ".join(["watch", *groups]) + "\n").encode())
        buf = b""
        while True:
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                yield None
                continue
            if not chunk:
                raise ConnectionError("jff closed the watch connection")
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    yield json.loads(line.decode("utf-8"))
                except ValueError:
                    logger.warning("jff watch: unparsable line %r", line[:200])
    finally:
        s.close()


def validate_type(
    value: Any,
    expected_type: TypeInput,
    name: str = "value",
    allow_none: bool = False,
    optional: bool = False,
) -> bool:
    current_type = expected_type
    if optional:
        allow_none = True
    origin = get_origin(current_type)
    args = get_args(current_type)
    if origin is Union and type(None) in args:
        allow_none = True
        inner = tuple(t for t in args if t is not type(None))
        current_type = inner[0] if len(inner) == 1 else Union[inner]
        origin = get_origin(current_type)
        args = get_args(current_type)
    if allow_none and value is None:
        return True
    if value is None:
        raise TypeError(f"Invalid {name}: Expected {expected_type}, got None.")
    if current_type is Any:
        return True
    if origin is Union:
        for t in args:
            try:
                if validate_type(value, t, name=name):
                    return True
            except TypeError:
                continue
        names = ", ".join(t.__name__ for t in args if hasattr(t, "__name__"))
        raise TypeError(
            f"Invalid {name}: Expected one of ({names}), got {type(value).__name__}"
        )
    if origin in (list, tuple):
        if not isinstance(value, origin):
            raise TypeError(f"Invalid {name}: Expected {origin.__name__}")
        return True
    if not isinstance(current_type, type):
        return True
    if not isinstance(value, current_type):
        raise TypeError(
            f"Invalid {name}: Expected {current_type.__name__}, got {type(value).__name__}"
        )
    return True


def type_checked(func: Callable) -> Callable:
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            annotations = typing.get_type_hints(func)
        except NameError:
            return func(*args, **kwargs)
        for arg_name, arg_value in kwargs.items():
            expected = annotations.get(arg_name)
            if expected:
                validate_type(arg_value, expected, name=arg_name)
        return func(*args, **kwargs)

    return wrapper


def apply_type_checked(cls: type) -> type:
    for name, method in vars(cls).items():
        if isinstance(method, (classmethod, staticmethod)):
            setattr(cls, name, type(method)(type_checked(method.__func__)))
        elif callable(method) and not name.startswith("__"):
            setattr(cls, name, type_checked(method))
    return cls


def handle_ipc_error(func):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except (
            socket.error,
            ConnectionRefusedError,
            BrokenPipeError,
            json.JSONDecodeError,
            RuntimeError,
        ) as e:
            logger.error(f"jff IPC error in '{func.__name__}': {e}")
            self.is_connected_flag = False
            return None
        except Exception as e:
            logger.error(f"Unexpected error in '{func.__name__}': {e}")
            return None

    return wrapper


@apply_type_checked
class IPC:
    # Whether this jff knows ``window-thumbnail ... raw``, until it says it does not.
    _raw_thumbnails = True

    def __init__(self):
        self.is_connected_flag = False
        self.socket_path = _jff_socket_path()
        self.connect_compositor()

    def connect_compositor(self) -> bool:
        try:
            jff_msg("status")
            self.is_connected_flag = True
            self.socket_path = _jff_socket_path()
            logger.info("Connected to jff.")
            return True
        except Exception as e:
            logger.error(f"Failed to connect to jff: {e}")
            self.is_connected_flag = False
            return False

    def ensure_ipc_connection(self) -> bool:
        if not self.is_connected():
            self.connect_compositor()
        return self.is_connected()

    def is_connected(self) -> bool:
        return self.is_connected_flag

    def close(self) -> None:
        self.is_connected_flag = False

    @handle_ipc_error
    def clear_bindings(self):
        return False

    @handle_ipc_error
    def list_windows(self) -> List[Dict[str, Any]]:
        r = jff_msg("status")
        if not r.get("ok"):
            return []
        return [self._window_to_jfshell(v) for v in r.get("windows", [])]

    @handle_ipc_error
    def get_windows(self):
        return self.list_windows()

    @handle_ipc_error
    def list_workspaces(self) -> List[Dict[str, Any]]:
        return self.get_workspaces()

    @handle_ipc_error
    def get_workspaces(self) -> List[Dict[str, Any]]:
        r = jff_msg("workspaces")
        if not r.get("ok"):
            return []
        cur, count = r.get("workspace", 1), r.get("count", 1)
        return [
            {
                "id": i,
                "idx": i,
                "name": str(i),
                "is_active": i == cur,
                "is_focused": i == cur,
                "output": None,
            }
            for i in range(1, count + 1)
        ]

    @handle_ipc_error
    def list_outputs(self) -> List[Dict[str, Any]]:
        """Every monitor jff drives, with the area it covers in the shared space.

        Taken from the ``watch`` snapshot: ``status`` only names monitors that
        have a window on them. Callers index this like a list
        (``outputs[0]["name"]``, ``for o in outputs``).
        """
        snap = jff_snapshot(("outputs",))
        return [self._output_to_jfshell(o) for o in snap.get("outputs", [])]

    @handle_ipc_error
    def get_version(self) -> str:
        return "jff"

    @handle_ipc_error
    def get_focused_window(self) -> Optional[Dict[str, Any]]:
        r = jff_msg("focused")
        if not r.get("ok") or not r.get("window"):
            return None
        return self._window_to_jfshell(r["window"])

    @handle_ipc_error
    def get_window(self, id: int) -> Optional[Dict[str, Any]]:
        r = jff_msg(f"window-info {int(id)}")
        if not r.get("ok") or not r.get("window"):
            return None
        return self._window_to_jfshell(r["window"])

    @handle_ipc_error
    def get_window_thumbnail(
        self,
        window_id: int,
        max_width: int = 320,
        max_height: int = 200,
        raw: bool = False,
        own: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Ask jff for a small picture of a window (``window-thumbnail``).

        Args:
            raw: Ask for bare pixels (premultiplied RGBA) instead of a PNG, which is
                much less work for both sides. An older jff still gives a PNG.
            own: Of a window in a container, draw the window alone and not the
                whole container.

        Returns ``{"path", "width", "height", "format"}`` with a format of ``png`` or
        ``rgba``, or None when jff has no such command (an older jff) or cannot draw
        the window right now.
        """
        command = f"window-thumbnail {int(window_id)} {int(max_width)} {int(max_height)}"
        if own:
            command += " own"
        r: Dict[str, Any] = {}
        if raw and self._raw_thumbnails:
            r = jff_msg(command + " raw")
            # What a jff without the word says; a window it can't draw is another error.
            error = str(r.get("error") or "")
            if not r.get("ok") and ("raw" in error or "optionally" in error):
                self._raw_thumbnails = False
        if not raw or not self._raw_thumbnails:
            r = jff_msg(command)
        if not r.get("ok") or not r.get("path"):
            return None
        return {
            "path": r["path"],
            "width": int(r.get("width", 0)),
            "height": int(r.get("height", 0)),
            "format": r.get("format") or "png",
        }

    @handle_ipc_error
    def get_theme(self) -> Optional[Dict[str, Any]]:
        """The ``theme`` block of jff's config, None from a jff that has none."""
        r = jff_msg("theme")
        return r.get("theme") if r.get("ok") else None

    @handle_ipc_error
    def get_active_workspace_number(self) -> Optional[int]:
        r = jff_msg("workspaces")
        return r.get("workspace") if r.get("ok") else None

    @handle_ipc_error
    def get_focused_workspace(self) -> Optional[Dict[str, Any]]:
        r = jff_msg("workspaces")
        if not r.get("ok"):
            return None
        return {
            "id": r["workspace"],
            "idx": r["workspace"],
            "is_active": True,
            "is_focused": True,
        }

    @handle_ipc_error
    def get_focused_output(self) -> Optional[Dict[str, Any]]:
        fv = self.get_focused_window()
        if not fv or not fv.get("output"):
            return None
        name = fv["output"]
        return self.get_output(name) or {"name": name, "id": name}

    @handle_ipc_error
    def get_workspace_windows(self) -> List[Dict[str, Any]]:
        cur = self.get_active_workspace_number()
        if cur is None:
            return []
        return [v for v in self.list_windows() if v.get("workspace") == cur]

    @handle_ipc_error
    def get_workspace_by_name(self, name: str):
        return None

    @handle_ipc_error
    def close_window(self, window_id: int) -> bool:
        return bool(jff_msg(f"close {int(window_id)}").get("ok"))

    @staticmethod
    def _told(command: str, needs_new: str = "") -> str:
        """Runs a command; why it did not work, "" when it did.

        ``needs_new`` is what a jff that does not have the command cannot do.
        """
        try:
            reply = jff_msg(command)
        except Exception as e:
            logger.error(f"jff IPC error in '{command}': {e}")
            return "jff does not answer"
        if reply.get("ok"):
            return ""
        error = str(reply.get("error") or "it did not work")
        if needs_new and error.startswith("unknown command"):
            return f"{needs_new} needs a newer jff"
        return error[:1].upper() + error[1:]

    def capture_window(self, window_id: int) -> str:
        """Saves a picture of a window. "" or an error."""
        error = self._told(f"screenshot-window {int(window_id)}")
        if "no arguments" not in error and "unknown command" not in error.lower():
            return error
        # A jff that only takes the window in use
        if not self.set_focus(int(window_id)):
            return error
        time.sleep(0.3)
        return self._told("screenshot-window")

    def toggle_freeze(self, window_id: int) -> str:
        """Stops the app of a window, or lets it run on. "" or an error."""
        return self._told(f"toggle-freeze {int(window_id)}")

    def move_to_container(self, container: int, window_id: int) -> str:
        return self._told(
            f"move-to-container {int(container)} {int(window_id)}",
            "Moving a window to a container",
        )

    def container_with(self, other: int, window_id: int) -> str:
        """Puts a window into the container of another, or starts one with the two."""
        return self._told(
            f"container-with {int(other)} {int(window_id)}", "Starting a container"
        )

    def leave_container(self, window_id: int) -> str:
        return self._told(
            f"leave-container {int(window_id)}", "Taking a window out of a container"
        )

    @handle_ipc_error
    def stop_phone_cast(self) -> bool:
        return bool(jff_msg("phone-cast-stop all").get("ok"))

    @handle_ipc_error
    def list_containers(self) -> List[Dict[str, Any]]:
        """The tiling containers on the shown workspace, their windows in tab order."""
        r = jff_msg("containers")
        return (r.get("containers") or []) if r.get("ok") else []

    @handle_ipc_error
    def set_focus(self, window_id: int) -> bool:
        return bool(jff_msg(f"focus {int(window_id)}").get("ok"))

    @handle_ipc_error
    def focus_workspace(self, number: int) -> bool:
        return bool(jff_msg(f"workspace {int(number)}").get("ok"))

    @handle_ipc_error
    def set_workspace(self, number: int) -> bool:
        return self.focus_workspace(number)

    @handle_ipc_error
    def focus_workspace_up(self) -> bool:
        return bool(jff_msg("workspace prev").get("ok"))

    @handle_ipc_error
    def focus_workspace_down(self) -> bool:
        return bool(jff_msg("workspace next").get("ok"))

    @handle_ipc_error
    def move_window_to_workspace(self, ws_reference, window_id=None) -> bool:
        n = ws_reference if isinstance(ws_reference, int) else int(str(ws_reference))
        cmd = f"move-to-workspace {n}" + (
            f" {int(window_id)}" if window_id is not None else ""
        )
        return bool(jff_msg(cmd).get("ok"))

    @handle_ipc_error
    def fullscreen_window(self, window_id=None) -> bool:
        cmd = "fullscreen" + (f" {int(window_id)}" if window_id is not None else "")
        return bool(jff_msg(cmd).get("ok"))

    @handle_ipc_error
    def maximize_column(self, window_id=None) -> bool:
        cmd = "maximize" + (f" {int(window_id)}" if window_id is not None else "")
        return bool(jff_msg(cmd).get("ok"))

    @handle_ipc_error
    def set_window_fullscreen(self, window_id, on: bool = True) -> bool:
        cmd = ("fullscreen" if on else "unfullscreen") + (
            f" {int(window_id)}" if window_id is not None else ""
        )
        return bool(jff_msg(cmd).get("ok"))

    @handle_ipc_error
    def set_window_maximized(self, window_id=None, on: bool = True) -> bool:
        cmd = ("maximize" if on else "unmaximize") + (
            f" {int(window_id)}" if window_id is not None else ""
        )
        return bool(jff_msg(cmd).get("ok"))

    @handle_ipc_error
    def set_tiling_maximized(self, window_id, on: bool = True) -> bool:
        return self.set_window_maximized(window_id, on)

    @handle_ipc_error
    def get_windows_from_active_workspace(self) -> List[int]:
        return [v["id"] for v in self.get_workspace_windows() or []]

    @handle_ipc_error
    def set_window_always_on_top(self, window_id, on: bool = True) -> bool:
        cmd = ("always-on-top" if on else "not-always-on-top") + (
            f" {int(window_id)}" if window_id is not None else ""
        )
        return bool(jff_msg(cmd).get("ok"))

    @handle_ipc_error
    def set_window_sticky(self, window_id, on: bool = True) -> bool:
        cmd = ("sticky" if on else "unsticky") + (
            f" {int(window_id)}" if window_id is not None else ""
        )
        return bool(jff_msg(cmd).get("ok"))

    BRIGHTNESS_ACTIONS = ("get", "up", "down", "set")

    @classmethod
    def brightness_command(
        cls,
        action: str = "get",
        percent: Optional[int] = None,
        monitor: Optional[str] = None,
    ) -> str:
        """The ``brightness [get|up [N]|down [N]|set N] [MONITOR]`` line for jff.

        ``up``/``down`` take an optional step and ``set`` a required level, all
        percents in 1..100. ``monitor`` is an output name as ``outputs`` lists
        it and goes last; without it jff uses the monitor under the pointer.
        Raises ValueError for anything jff would refuse.
        """
        if action not in cls.BRIGHTNESS_ACTIONS:
            raise ValueError(f"unknown brightness action {action!r}")
        words = ["brightness", action]
        if action == "get":
            if percent is not None:
                raise ValueError("brightness get takes no value")
        elif percent is None:
            if action == "set":
                raise ValueError("brightness set needs a value")
        else:
            if isinstance(percent, bool) or not isinstance(percent, int):
                raise ValueError("brightness value must be an int")
            if not 1 <= percent <= 100:
                raise ValueError("brightness value must be 1..100")
            words.append(str(percent))
        if monitor is not None:
            # jff reads an all-digit last word as the value, never as a name.
            if not monitor or monitor.isdigit() or any(c.isspace() for c in monitor):
                raise ValueError(f"{monitor!r} is not a monitor name")
            words.append(monitor)
        return " ".join(words)

    @staticmethod
    def output_names(reply: Any) -> List[str]:
        """Monitor names of an ``outputs`` reply, in jff's order."""
        if not isinstance(reply, dict) or not reply.get("ok"):
            return []
        outputs = reply.get("outputs")
        if not isinstance(outputs, list):
            return []
        return [
            o["name"]
            for o in outputs
            if isinstance(o, dict) and isinstance(o.get("name"), str) and o["name"]
        ]

    def brightness_monitors(self) -> List[str]:
        """Names to pass as ``MONITOR`` (from ``outputs``); empty when jff is unreachable."""
        try:
            return self.output_names(jff_msg("outputs"))
        except (OSError, json.JSONDecodeError):
            return []

    def brightness(
        self,
        action: str = "get",
        percent: Optional[int] = None,
        monitor: Optional[str] = None,
    ) -> dict:
        """Run jff's ``brightness`` command and return its JSON reply.

        Never raises: a bad argument or an unreachable jff comes back as
        ``{"ok": False, "error": ...}`` like a refusal from jff. A backlight
        reply carries ``percent``; a DDC/CI reply carries ``"pending": True``,
        the chosen ``output`` and no level.
        """
        try:
            reply = jff_msg(self.brightness_command(action, percent, monitor))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except (OSError, json.JSONDecodeError) as e:
            return {"ok": False, "error": f"jff did not answer: {e}"}
        return reply if isinstance(reply, dict) else {"ok": False, "error": "bad reply"}

    @handle_ipc_error
    def move_window_to_monitor(self, window_id=None, target: str = "next") -> bool:
        """Send a window to another monitor with jff's ``move-to-monitor``.

        ``target`` is left, right, up, down, next, prev or a monitor name.
        """
        cmd = f"move-to-monitor {target}" + (
            f" {int(window_id)}" if window_id is not None else ""
        )
        return bool(jff_msg(cmd).get("ok"))

    @staticmethod
    def output_create_command(width: int = 1920, height: int = 1080) -> str:
        """The ``output create WxH`` line of jff, for a transient output."""
        for value in (width, height):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("output size must be positive integers")
        return f"output create {width}x{height}"

    @handle_ipc_error
    def create_output(self, width: int = 1920, height: int = 1080) -> Optional[str]:
        """Create a transient output and return its name (e.g. ``TRANSIENT-0``).

        Returns None when jff refuses or does not name the new output.
        """
        reply = jff_msg(self.output_create_command(width, height))
        name = reply.get("output") if reply.get("ok") else None
        return name if isinstance(name, str) and name else None

    @handle_ipc_error
    def run_cmd(self, cmd: str) -> bool:
        """Run ``cmd`` through jff's ``spawn-sh`` (i.e. ``sh -c <cmd>``).

        The child inherits jff's environment, so it sees WAYLAND_DISPLAY,
        DISPLAY (xwayland-satellite), XCURSOR_*, JFF_SOCKET, etc.
        """
        return bool(jff_msg(f"spawn-sh {cmd}").get("ok"))

    @handle_ipc_error
    def toggle_overview(self) -> bool:
        return bool(jff_msg("toggle-overview").get("ok"))

    @handle_ipc_error
    def toggle_show_desktop(self) -> Optional[bool]:
        """Toggle jff's ``show-desktop``; does not minimize anything itself.

        The first call minimizes every shown window, the second one restores
        them. Returns whether the desktop is shown now (``active`` in jff's
        reply), or None when jff declined or cannot be reached.
        """
        reply = jff_msg("show-desktop")
        if not reply.get("ok"):
            return None
        return bool(reply.get("active"))

    @handle_ipc_error
    def open_overview(self) -> bool:
        return self._set_overview(True)

    @handle_ipc_error
    def close_overview(self) -> bool:
        return self._set_overview(False)

    def _set_overview(self, want: bool) -> bool:
        """jff only has ``toggle-overview``, so check the state first.

        The reply says which state it ended in (it can decline, e.g. while a
        window is being moved), so the result is whether ``want`` was reached.
        """
        if self.is_overview_active() == want:
            return True
        r = jff_msg("toggle-overview")
        return bool(r.get("ok")) and bool(r.get("open")) == want

    @handle_ipc_error
    def set_option_values(self, values):
        return {"status": "success"}

    @handle_ipc_error
    def get_option_value(self, option):
        return {"value": "alpha animate"} if option == "core/plugins" else {"value": ""}

    @handle_ipc_error
    def connect_client(self, path):
        return True

    @handle_ipc_error
    def list_input_devices(self):
        return []

    @handle_ipc_error
    def configure_input_device(self, id, enabled):
        pass

    @handle_ipc_error
    def set_window_alpha(self, *a, **k):
        return False

    @handle_ipc_error
    def get_window_alpha(self, window_id):
        return {"alpha": 1.0}

    @handle_ipc_error
    def set_window_property(self, *a, **k):
        return False

    @handle_ipc_error
    def get_window_property(self, *a, **k):
        return None

    @handle_ipc_error
    def configure_window(self, *a, **k):
        return False

    @handle_ipc_error
    def move_cursor(self, x, y) -> bool:
        """Put the pointer at x, y (pixels in the shared space)."""
        r = jff_msg(f"move-cursor {int(round(x))} {int(round(y))}")
        return bool(r.get("ok"))

    @handle_ipc_error
    def type_key(self, key: str) -> bool:
        """Press and release a key (``ctrl+v``) in the window with the keyboard."""
        return bool(jff_msg(f"type-key {key}").get("ok"))

    @handle_ipc_error
    def get_output(self, output_id):
        for o in self.list_outputs() or []:
            if o["id"] == output_id or o["name"] == output_id:
                return o
        return None

    @handle_ipc_error
    def list_layers(self):
        return jff_snapshot(("layers",)).get("layers", [])

    @handle_ipc_error
    def get_keyboard_layouts(self):
        return {}

    @handle_ipc_error
    def pick_window(self):
        return None

    @handle_ipc_error
    def pick_color(self):
        return None

    @handle_ipc_error
    def get_overview_state(self):
        return {"is_open": self.is_overview_active()}

    @handle_ipc_error
    def quit(self, skip_confirmation=False):
        return False

    @handle_ipc_error
    def toggle_window_floating(self, window_id=None):
        return False

    @handle_ipc_error
    def focus_column(self, number):
        return False

    @handle_ipc_error
    def focus_column_right(self):
        return False

    @handle_ipc_error
    def focus_column_left(self):
        return False

    @handle_ipc_error
    def focus_column_last(self):
        return False

    @handle_ipc_error
    def focus_column_right_or_first(self):
        return False

    @handle_ipc_error
    def focus_column_or_monitor_left(self):
        return False

    @handle_ipc_error
    def focus_column_left_or_last(self):
        return False

    @handle_ipc_error
    def focus_monitor_right(self):
        return False

    @handle_ipc_error
    def focus_monitor_left(self):
        return False

    @handle_ipc_error
    def focus_monitor_up(self):
        return False

    @handle_ipc_error
    def focus_monitor_down(self):
        return False

    @handle_ipc_error
    def center_column(self):
        return False

    @handle_ipc_error
    def set_column_width(self, change):
        return False

    @handle_ipc_error
    def is_overview_active(self) -> bool:
        return bool(jff_snapshot(("modes",)).get("overview"))

    @handle_ipc_error
    def get_overview_output(self) -> Optional[str]:
        """Name of the monitor the overview is open on, None when it is closed."""
        return jff_snapshot(("modes",)).get("overview_output") or None

    @handle_ipc_error
    def move_column_left(self):
        return False

    @handle_ipc_error
    def move_column_right(self):
        return False

    @handle_ipc_error
    def move_column_to_monitor_left(self):
        return False

    @handle_ipc_error
    def move_column_to_monitor_right(self):
        return False

    @handle_ipc_error
    def move_window_down_or_to_workspace_below(self):
        return False

    @handle_ipc_error
    def move_window_up_or_to_workspace_above(self):
        return False

    @handle_ipc_error
    def set_column_display(self, display):
        return False

    @handle_ipc_error
    def set_dynamic_cast_window(self, window_id=None):
        return False

    @handle_ipc_error
    def set_dynamic_cast_monitor(self, output_name=None):
        return False

    @handle_ipc_error
    def clear_dynamic_cast_target(self):
        return False

    @handle_ipc_error
    def stop_cast(self, session_id):
        return False

    @handle_ipc_error
    def watch(self, events=None):
        return None

    @handle_ipc_error
    def read_next_event(self):
        return None

    @staticmethod
    def _window_to_jfshell(v: dict) -> dict:
        return {
            "id": v.get("id"),
            "title": v.get("title") or "",
            "app_id": v.get("app_id") or "nil",
            "app-id": v.get("app_id") or "nil",
            "pid": v.get("pid", -1),  # -1 = unknown; consumers must not signal it
            "workspace_id": v.get("workspace"),
            "workspace": v.get("workspace"),
            "is_focused": bool(v.get("focused")),
            "focused": bool(v.get("focused")),
            "fullscreen": bool(v.get("fullscreen")),
            "maximized": bool(v.get("maximized")),
            "output": v.get("output"),
            "output-name": v.get("output"),
            "output-id": v.get("output"),
            "always-on-top": bool(v.get("always_on_top")),
            "sticky": bool(v.get("sticky")),
            "frozen": bool(v.get("frozen")),  # jff paused the window's process
            "urgent": bool(v.get("urgent")),
            "container": v.get("container"),
            "icon": v.get("icon"),  # {"name", "path"} the client gave its window
            "geometry": {
                "x": v.get("x", 0),
                "y": v.get("y", 0),
                "width": v.get("width", 0),
                "height": v.get("height", 0),
            },
            "role": "toplevel",
            "type": "toplevel",
            "mapped": True,
            "focusable": True,
        }

    @staticmethod
    def _output_to_jfshell(o: dict) -> dict:
        geo = {
            "x": o.get("x", 0),
            "y": o.get("y", 0),
            "width": o.get("width", 0),
            "height": o.get("height", 0),
        }
        return {
            "id": o.get("name"),
            "name": o.get("name"),
            "geometry": dict(geo),
            "workarea": dict(geo),
            "logic": dict(geo),
            "scanout": bool(o.get("scanout")),
        }
