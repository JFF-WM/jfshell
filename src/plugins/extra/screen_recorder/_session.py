"""One desktop recording: the compositor, the GPU buffers and the encoder helper.

jff draws every monitor (or the one window chosen) into a dmabuf allocated here (GBM) and
``jff-desktop-encode`` imports it into VAAPI and encodes it on the GPU. No pixel
is copied by the CPU. The compositor side speaks the Wayland wire protocol
directly, on a connection of its own, so it can run in a worker thread.
"""

import array
import os
import select
import socket
import struct
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional



from src.shared.i18n import tr

from ._recording import (
    MSG_FRAME,
    MSG_PAUSE,
    MSG_RESUME,
    MSG_STOP,
    RecorderError,
    RecordingSettings,
    choose_format,
    gpu_codec,
    i32,
    pack_frame,
    pack_setup,
    read_string,
    segment_path,
    string,
    u32,
)
from ._region import Region, region_pixels

DISPLAY, REGISTRY = 1, 2
OPTION_PAINT_CURSORS = 1
FAIL_REASONS = {0: "unknown", 1: "buffer_constraints", 2: "stopped"}
DESKTOP_MANAGER = "ext_desktop_image_capture_source_manager_v1"
OUTPUT_MANAGER = "ext_output_image_capture_source_manager_v1"
WINDOW_MANAGER = "ext_foreign_toplevel_image_capture_source_manager_v1"
TOPLEVEL_LIST = "ext_foreign_toplevel_list_v1"
# jff names a window ``jff-<id>``, the id ``jff msg windows`` reports.
WINDOW_PREFIX = "jff-"
WL_OUTPUT = "wl_output"
WL_OUTPUT_NAME_SINCE = 4
COPY_MANAGER = "ext_image_copy_capture_manager_v1"
DMABUF_MANAGER = "zwp_linux_dmabuf_v1"
GBM_BO_USE_RENDERING = 1 << 2
RING = 3
MAX_FAILURES = 10
HELPER_TIMEOUT = 10.0
STOP_TIMEOUT = 30


class Gbm:
    """The few libgbm calls that make a dmabuf, through ctypes."""

    def __init__(self, node: str) -> None:
        import ctypes
        import ctypes.util

        name = ctypes.util.find_library("gbm") or "libgbm.so.1"
        try:
            lib = ctypes.CDLL(name)
        except OSError as err:
            raise RecorderError(f"libgbm is not available: {err}") from None
        self.c = ctypes
        self.lib = lib
        vp, c_u32, c_u64 = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64
        lib.gbm_create_device.restype = vp
        lib.gbm_create_device.argtypes = [ctypes.c_int]
        lib.gbm_device_destroy.argtypes = [vp]
        self.modifiers2 = hasattr(lib, "gbm_bo_create_with_modifiers2")
        if self.modifiers2:
            lib.gbm_bo_create_with_modifiers2.restype = vp
            lib.gbm_bo_create_with_modifiers2.argtypes = [
                vp,
                c_u32,
                c_u32,
                c_u32,
                ctypes.POINTER(c_u64),
                ctypes.c_uint,
                c_u32,
            ]
        lib.gbm_bo_create_with_modifiers.restype = vp
        lib.gbm_bo_create_with_modifiers.argtypes = [
            vp,
            c_u32,
            c_u32,
            c_u32,
            ctypes.POINTER(c_u64),
            ctypes.c_uint,
        ]
        lib.gbm_bo_get_fd.restype = ctypes.c_int
        lib.gbm_bo_get_fd.argtypes = [vp]
        lib.gbm_bo_get_plane_count.restype = ctypes.c_int
        lib.gbm_bo_get_plane_count.argtypes = [vp]
        lib.gbm_bo_get_stride_for_plane.restype = c_u32
        lib.gbm_bo_get_stride_for_plane.argtypes = [vp, ctypes.c_int]
        lib.gbm_bo_get_offset.restype = c_u32
        lib.gbm_bo_get_offset.argtypes = [vp, ctypes.c_int]
        lib.gbm_bo_get_modifier.restype = c_u64
        lib.gbm_bo_get_modifier.argtypes = [vp]
        lib.gbm_bo_destroy.argtypes = [vp]
        self.node = node
        self.fd = os.open(node, os.O_RDWR | os.O_CLOEXEC)
        self.dev = lib.gbm_create_device(self.fd)
        if not self.dev:
            os.close(self.fd)
            raise RecorderError(f"gbm could not open {node}")

    def create(self, width: int, height: int, fmt: int, modifiers: List[int]) -> Any:
        """Allocate one buffer object in ``fmt`` with one of ``modifiers``."""
        mods = (self.c.c_uint64 * len(modifiers))(*modifiers)
        if self.modifiers2:
            bo = self.lib.gbm_bo_create_with_modifiers2(
                self.dev, width, height, fmt, mods, len(modifiers), GBM_BO_USE_RENDERING
            )
        else:
            bo = self.lib.gbm_bo_create_with_modifiers(
                self.dev, width, height, fmt, mods, len(modifiers)
            )
        if not bo:
            raise RecorderError(f"gbm could not allocate a {width}x{height} buffer")
        return bo

    def destroy(self, bo: Any) -> None:
        """Free a buffer object."""
        self.lib.gbm_bo_destroy(bo)

    def close(self) -> None:
        """Free the device and close the render node."""
        self.lib.gbm_device_destroy(self.dev)
        os.close(self.fd)


def render_node(dev_bytes: bytes) -> str:
    """The /dev/dri/renderD* node that the dev_t jff sent belongs to.

    Args:
        dev_bytes: The device jff draws on, as the session sent it.

    Returns:
        Path of the node.

    Raises:
        RecorderError: No node matches.
    """
    if len(dev_bytes) < 8:
        raise RecorderError("jff sent no usable render device")
    dev = int.from_bytes(dev_bytes[:8], "little")
    try:
        names = sorted(os.listdir("/dev/dri"))
    except OSError as err:
        raise RecorderError(f"can't list /dev/dri: {err}") from None
    for name in names:
        path = os.path.join("/dev/dri", name)
        try:
            if os.stat(path).st_rdev == dev:
                return path
        except OSError:
            continue
    raise RecorderError("no node in /dev/dri is the device jff draws on")


class Wire:
    """A Wayland client connection: messages out, events in."""

    def __init__(self, path: str) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.connect(path)
        except OSError as err:
            self.sock.close()
            raise RecorderError(f"can't connect to {path}: {err}") from None
        self.rx = b""

    def send(self, obj: int, opcode: int, payload: bytes = b"", fds: Any = ()) -> None:
        """Send one request, with file descriptors when ``fds`` is given."""
        msg = struct.pack("<II", obj, ((8 + len(payload)) << 16) | opcode) + payload
        if fds:
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds))]
            self.sock.sendmsg([msg], anc)
        else:
            self.sock.sendall(msg)

    def fileno(self) -> int:
        """File descriptor to wait on."""
        return self.sock.fileno()

    def read(self) -> None:
        """Read what the compositor sent."""
        chunk = self.sock.recv(1 << 20)
        if not chunk:
            raise RecorderError("compositor closed the connection")
        self.rx += chunk

    def events(self) -> Any:
        """Yield (object, opcode, body) of every complete event received."""
        while len(self.rx) >= 8:
            obj, word = struct.unpack_from("<II", self.rx)
            size, opcode = word >> 16, word & 0xFFFF
            if len(self.rx) < size:
                return
            body, self.rx = self.rx[8:size], self.rx[size:]
            yield obj, opcode, body

    def close(self) -> None:
        """Close the connection."""
        self.sock.close()


class DesktopRecorder:
    """Records the whole desktop, one monitor or one window to video files until told to stop."""

    def __init__(
        self,
        settings: RecordingSettings,
        logger: Any,
        region: Optional[Region] = None,
    ) -> None:
        """Prepare a recording.

        Args:
            settings: What to record and how.
            logger: Object with ``info``.
            region: Only record this part of the monitor ``settings.output``.
        """
        self.settings = settings
        self.region = region
        self.logger = logger
        self.wire: Optional[Wire] = None
        self.next_id = 3
        self.globals: Dict[str, List[Any]] = {}
        self.callbacks: set = set()
        self.done: set = set()
        self.session: Optional[int] = None
        self.size: Optional[Any] = None
        self.dma_device: Optional[bytes] = None
        self.dma_formats: Dict[int, List[int]] = {}
        self.dmabuf: Optional[int] = None
        self.dma_fourcc: Optional[int] = None
        self.gbm: Optional[Gbm] = None
        self.buffers: List[Dict[str, Any]] = []
        self.ring = 0
        self.helper: Optional[subprocess.Popen] = None
        self.helper_sock: Optional[socket.socket] = None
        self.segment = 0
        self.segment_started = 0.0
        self.finished_time = 0.0
        self.paused_time = 0.0
        self.paused_since: Optional[float] = None
        self.segment_open = False
        self.first_ack_pending = False
        self.configured = False
        self.dirty = False
        self.session_stopped = False
        self.frame: Optional[int] = None
        self.frame_state: Any = None
        self.failures = 0
        self.files: List[str] = []
        self.output_names: Dict[int, str] = {}
        self.toplevels: Optional[int] = None
        self.handles: Dict[int, Dict[str, Any]] = {}
        self.bind_log: List[str] = []

    def alloc(self) -> int:
        """Next free object id."""
        i = self.next_id
        self.next_id += 1
        return i

    def send(self, *a: Any, **kw: Any) -> None:
        """Send a request on the compositor connection."""
        assert self.wire is not None
        self.wire.send(*a, **kw)

    def pump(self, timeout: float) -> bool:
        """Wait up to ``timeout`` seconds for events and handle them."""
        assert self.wire is not None
        ready, _, _ = select.select([self.wire], [], [], timeout)
        if not ready:
            return False
        self.wire.read()
        for obj, opcode, body in self.wire.events():
            self.handle(obj, opcode, body)
        return True

    def roundtrip(self) -> None:
        """Wait until the compositor has handled everything sent so far."""
        cb = self.alloc()
        self.callbacks.add(cb)
        self.send(DISPLAY, 0, u32(cb))
        deadline = time.monotonic() + 5
        while cb not in self.done:
            if time.monotonic() > deadline:
                raise RecorderError("the compositor did not answer")
            self.pump(0.5)

    def bind(self, interface: str, version: int, index: int = 0) -> int:
        """Bind a global and return the new object id.

        Args:
            interface: Interface name.
            version: Highest version wanted.
            index: Which of several globals of that interface.
        """
        name, offered = self.globals[interface][index]
        obj = self.alloc()
        self.bind_log.append(
            f"{interface} v{min(version, offered)} (offered v{offered})"
        )
        self.send(
            REGISTRY, 0, u32(name) + string(interface) + u32(min(version, offered), obj)
        )
        return obj

    def handle(self, obj: int, opcode: int, body: bytes) -> None:
        """Route one event."""
        if obj == DISPLAY and opcode == 0:
            target, code = struct.unpack_from("<II", body)
            raise RecorderError(
                "protocol error on object %d, code %d: %s (binds sent: %s)"
                % (
                    target,
                    code,
                    read_string(body, 8)[0],
                    ", ".join(self.bind_log) or "none",
                )
            )
        elif obj == REGISTRY and opcode == 0:
            (num,) = struct.unpack_from("<I", body)
            interface, at = read_string(body, 4)
            (version,) = struct.unpack_from("<I", body, at)
            self.globals.setdefault(interface, []).append((num, version))
        elif obj in self.output_names and opcode == 4:
            self.output_names[obj] = read_string(body, 0)[0]
        elif obj == self.toplevels and opcode == 0:
            (handle,) = struct.unpack_from("<I", body)
            self.handles[handle] = {"identifier": "", "done": False, "closed": False}
        elif obj in self.handles:
            self.on_handle(self.handles[obj], opcode, body)
        elif opcode == 0 and obj in self.callbacks:
            self.done.add(obj)
        elif obj == self.session:
            self.on_session(opcode, body)
        elif obj == self.frame:
            self.on_frame(opcode, body)

    def on_handle(self, info: Dict[str, Any], opcode: int, body: bytes) -> None:
        """Handle an event of a window handle (only what a window is found by)."""
        if opcode == 0:
            info["closed"] = True
        elif opcode == 1:
            info["done"] = True
        elif opcode == 4:
            info["identifier"] = read_string(body, 0)[0]

    def on_session(self, opcode: int, body: bytes) -> None:
        """Handle an event of the capture session."""
        if opcode == 0:
            self.size = struct.unpack_from("<II", body)
            self.dma_device = None
            self.dma_formats = {}
            self.configured = False
            self.dirty = True
        elif opcode == 2:
            (length,) = struct.unpack_from("<I", body)
            self.dma_device = bytes(body[4 : 4 + length])
        elif opcode == 3:
            (fmt,) = struct.unpack_from("<I", body)
            (length,) = struct.unpack_from("<I", body, 4)
            count = length // 8
            self.dma_formats[fmt] = list(struct.unpack_from("<%dQ" % count, body, 8))
        elif opcode == 4:
            self.configured = True
        elif opcode == 5:
            self.session_stopped = True

    def on_frame(self, opcode: int, body: bytes) -> None:
        """Handle an event of the frame being captured."""
        if opcode == 3:
            self.frame_state = "ready"
        elif opcode == 4:
            (reason,) = struct.unpack_from("<I", body)
            self.frame_state = ("failed", FAIL_REASONS.get(reason, str(reason)))

    def connect(self) -> None:
        """Open the connection and the capture session of the desktop, a monitor or a window."""
        runtime = os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
        display = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
        path = display if os.path.isabs(display) else os.path.join(runtime, display)
        self.wire = Wire(path)
        self.send(DISPLAY, 1, u32(REGISTRY))
        self.roundtrip()
        if self.settings.window:
            wanted = (TOPLEVEL_LIST, WINDOW_MANAGER)
        else:
            wanted = (OUTPUT_MANAGER if self.settings.output else DESKTOP_MANAGER,)
        for interface in (*wanted, COPY_MANAGER):
            if interface not in self.globals:
                raise RecorderError(f"the compositor does not advertise {interface}")
        if DMABUF_MANAGER in self.globals and self.globals[DMABUF_MANAGER][0][1] >= 2:
            self.dmabuf = self.bind(DMABUF_MANAGER, 3)
        copy = self.bind(COPY_MANAGER, 1)
        # libwayland wants new ids in sequence: allocate `source` right before the
        # request that uses it, after every bind (find_output binds wl_outputs too).
        if self.settings.window:
            handle = self.find_window(self.settings.window)
            manager = self.bind(WINDOW_MANAGER, 1)
            source = self.alloc()
            self.send(manager, 0, u32(source, handle))
        elif self.settings.output:
            output = self.find_output(self.settings.output)
            manager = self.bind(OUTPUT_MANAGER, 1)
            source = self.alloc()
            self.send(manager, 0, u32(source, output))
        else:
            manager = self.bind(DESKTOP_MANAGER, 1)
            source = self.alloc()
            self.send(manager, 0, u32(source))
        self.session = self.alloc()
        # A window's picture has no cursor in it, so there is none to paint.
        paint = self.settings.cursor and not self.settings.window
        options = OPTION_PAINT_CURSORS if paint else 0
        self.send(copy, 0, u32(self.session, source, options))
        deadline = time.monotonic() + 5
        while not (self.configured or self.session_stopped):
            if time.monotonic() > deadline:
                raise RecorderError("the session never told its buffer constraints")
            self.pump(0.25)
        if self.session_stopped:
            if self.settings.window:
                raise RecorderError(
                    "the session was stopped at once (the window has nothing on "
                    "screen yet, or was closed)"
                )
            raise RecorderError("the session was stopped at once (no monitor is on?)")

    def window_handle(self, window: str) -> Optional[int]:
        """The handle of the open window with id ``window``, None when there is none.

        Args:
            window: Id as ``jff msg windows`` reports it.
        """
        wanted = WINDOW_PREFIX + window
        for handle, info in self.handles.items():
            if info["done"] and not info["closed"] and info["identifier"] == wanted:
                return handle
        return None

    def find_window(self, window: str) -> int:
        """Bind the toplevel list and find the handle of window ``window``.

        Args:
            window: Id as ``jff msg windows`` reports it.

        Returns:
            The object id of the window's handle.

        Raises:
            RecorderError: No open window has that id.
        """
        self.toplevels = self.bind(TOPLEVEL_LIST, 1)
        # A handle's events end with ``done``, after the ``toplevel`` that made it.
        for _ in range(3):
            self.roundtrip()
        handle = self.window_handle(window)
        if handle is None:
            raise RecorderError(f"no window with id {window} is open")
        return handle

    def find_output(self, name: str) -> int:
        """Bind the wl_output of the monitor called ``name``.

        Args:
            name: Connector name, such as ``DP-1``.

        Returns:
            The object id of its wl_output.

        Raises:
            RecorderError: No such monitor, or the compositor gives no names.
        """
        offers = self.globals.get(WL_OUTPUT, [])
        if not offers:
            raise RecorderError("the compositor does not advertise wl_output")
        if any(version < WL_OUTPUT_NAME_SINCE for _, version in offers):
            raise RecorderError("the compositor's wl_output has no names (before v4)")
        for index in range(len(offers)):
            self.output_names[self.bind(WL_OUTPUT, WL_OUTPUT_NAME_SINCE, index)] = ""
        self.roundtrip()
        found = next((o for o, n in self.output_names.items() if n == name), None)
        for obj in self.output_names:
            if obj != found:
                self.send(obj, 0)
        if found is None:
            known = ", ".join(sorted(self.output_names.values())) or "none"
            raise RecorderError(f"no monitor called {name} (found: {known})")
        return found

    def release_buffer(self) -> None:
        """Free the dmabufs and the GBM device."""
        for entry in self.buffers:
            try:
                self.send(entry["id"], 0)
            except OSError:
                pass  # the compositor is gone; the buffer went with it
            if self.gbm is not None:
                self.gbm.destroy(entry["bo"])
            os.close(entry["fd"])
        self.buffers = []
        if self.gbm is not None:
            self.gbm.close()
            self.gbm = None

    def make_dmabufs(self) -> None:
        """RING dmabufs on the GPU jff draws on, as wl_buffers, in a format it offers."""
        assert self.size is not None
        width, height = self.size
        if self.dmabuf is None or self.dma_device is None:
            if self.settings.window:
                raise RecorderError(
                    "jff offers no dmabuf for the window (is it the TTY backend, "
                    "and does this jff offer dmabuf for window sources?)"
                )
            raise RecorderError(
                "jff offers no dmabuf for the desktop (is it the TTY backend?)"
            )
        fmt, modifiers = choose_format(self.dma_formats, self.settings.linear)
        self.gbm = Gbm(render_node(self.dma_device))
        self.dma_fourcc = fmt
        for _ in range(RING):
            bo = self.gbm.create(width, height, fmt, modifiers)
            fd = self.gbm.lib.gbm_bo_get_fd(bo)
            if fd < 0:
                raise RecorderError("gbm could not export a buffer")
            planes = self.gbm.lib.gbm_bo_get_plane_count(bo)
            modifier = self.gbm.lib.gbm_bo_get_modifier(bo)
            layout = [
                (
                    self.gbm.lib.gbm_bo_get_offset(bo, p),
                    self.gbm.lib.gbm_bo_get_stride_for_plane(bo, p),
                )
                for p in range(planes)
            ]
            params = self.alloc()
            self.send(self.dmabuf, 1, u32(params))
            for p, (offset, stride) in enumerate(layout):
                self.send(
                    params,
                    1,
                    u32(p, offset, stride, modifier >> 32, modifier & 0xFFFFFFFF),
                    fds=(fd,),
                )
            buffer = self.alloc()
            self.send(params, 3, u32(buffer, width, height, fmt, 0))
            self.send(params, 0)
            self.buffers.append(
                {
                    "bo": bo,
                    "fd": fd,
                    "id": buffer,
                    "layout": layout,
                    "modifier": modifier,
                }
            )
        self.ring = 0

    def helper_reply(self, what: str) -> str:
        """Wait for the helper's answer."""
        assert self.helper_sock is not None
        self.helper_sock.settimeout(HELPER_TIMEOUT)
        try:
            data = self.helper_sock.recv(1024)
        except OSError as err:
            raise RecorderError(f"{what}: {err}") from None
        text = data.decode(errors="replace").strip()
        if not text:
            raise RecorderError(f"{what}: the encoder helper exited")
        return text

    def start_helper(self) -> None:
        """Start ``jff-desktop-encode`` for the current picture and hand it the buffers."""
        assert self.size is not None and self.gbm is not None
        assert self.dma_fourcc is not None
        crop = region_pixels(self.region, self.size) if self.region else None
        picture = crop[2:] if crop else self.size
        codec = gpu_codec(self.settings.codec, picture)
        if codec is None:
            raise RecorderError(f"codec {self.settings.codec} has no VAAPI encoder")
        first = self.buffers[0]
        out = segment_path(self.settings.out_file, self.segment + 1)
        message = pack_setup(
            self.size,
            self.dma_fourcc,
            len(self.buffers),
            first["modifier"],
            first["layout"],
            self.settings.fps,
            self.settings.crf,
            codec,
            self.gbm.node,
            out,
            self.settings.audio or "",
            crop,
        )
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self.helper = subprocess.Popen(
                [self.settings.encoder, str(child.fileno())],
                pass_fds=(child.fileno(),),
                start_new_session=True,
            )
        finally:
            child.close()
        self.helper_sock = parent
        fds = array.array("i", [entry["fd"] for entry in self.buffers])
        parent.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, fds)])
        self.segment += 1
        self.segment_open = True
        self.first_ack_pending = True
        self.files.append(out)
        reply = self.helper_reply("starting the GPU encoder")
        if not reply.startswith("OK"):
            why = reply.removeprefix("ERR ").strip()
            if crop and why == "bad setup message":
                why = tr(
                    "jff-desktop-encode is too old to record a region and could "
                    "not be updated, see the panel log"
                )
            raise RecorderError(why)
        self.segment_started = time.monotonic()
        self.paused_time = 0.0
        self.logger.info(
            "Recording %dx%d at %s fps to %s (GPU: %s%s)"
            % (
                picture[0],
                picture[1],
                self.settings.fps,
                out,
                codec,
                ", audio: %s" % self.settings.audio if self.settings.audio else "",
            )
        )

    def segment_time(self) -> float:
        """Seconds in the current file, without the pauses."""
        now = self.paused_since if self.paused_since is not None else time.monotonic()
        return max(0.0, now - self.segment_started - self.paused_time)

    def position(self) -> float:
        """Seconds recorded so far, over every file. Any thread may ask."""
        return self.finished_time + (self.segment_time() if self.segment_open else 0.0)

    def set_paused(self, paused: bool) -> None:
        """Hold the recording or go on with it."""
        assert self.helper_sock is not None
        if paused:
            if self.frame_state is not None:
                # jff will not draw this picture again, so it goes in first.
                self.finish_frame()
            self.paused_since = time.monotonic()
            self.abort_frame()
        elif self.paused_since is not None:
            self.paused_time += time.monotonic() - self.paused_since
            self.paused_since = None
        try:
            self.helper_sock.send(pack_frame(MSG_PAUSE if paused else MSG_RESUME, 0, 0))
        except OSError:
            raise RecorderError("the GPU encoder stopped") from None
        if not paused and not self.dirty:
            self.request_frame()

    def write_frame(self) -> None:
        """Tell the helper to encode the buffer jff just drew into."""
        assert self.helper_sock is not None
        ts = int(self.segment_time() * 1e6)
        try:
            self.helper_sock.send(pack_frame(MSG_FRAME, self.ring, ts))
        except OSError:
            raise RecorderError("the GPU encoder stopped") from None
        self.ring = (self.ring + 1) % len(self.buffers)
        if self.first_ack_pending:
            # The first frame shows whether the GPU can take these buffers at all.
            reply = self.helper_reply("encoding the first frame")
            if not reply.startswith("OK"):
                raise RecorderError(reply.removeprefix("ERR ").strip())
            self.first_ack_pending = False

    def stop_helper(self) -> None:
        """Finish the current file: the last frame is held until now."""
        if self.helper is None:
            return
        length = self.segment_time()
        ts = int(length * 1e6)
        try:
            assert self.helper_sock is not None
            self.helper_sock.send(pack_frame(MSG_STOP, 0, ts))
            self.helper_sock.settimeout(STOP_TIMEOUT)
            self.helper_sock.recv(1024)
        except OSError:
            pass
        self.close_helper_socket()
        self.segment_open = False
        self.finished_time += length
        try:
            self.helper.wait(timeout=STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.helper.kill()
            self.helper.wait()
        self.helper = None

    def close_helper_socket(self) -> None:
        """Close the socket to the helper."""
        if self.helper_sock is not None:
            self.helper_sock.close()
            self.helper_sock = None

    def abort_helper(self) -> None:
        """After an error: end the file, or delete it when no frame ever went through."""
        if self.helper is None:
            return
        if not self.first_ack_pending:
            self.stop_helper()
            return
        self.helper.kill()
        self.helper.wait()
        self.helper = None
        self.close_helper_socket()
        self.first_ack_pending = False
        self.segment_open = False
        if self.files:
            path = self.files.pop()
            self.segment -= 1
            try:
                os.unlink(path)
            except OSError:
                pass

    def request_frame(self) -> None:
        """Ask jff to draw the next frame into the next buffer of the ring."""
        assert self.size is not None
        width, height = self.size
        self.frame = self.alloc()
        self.frame_state = None
        self.send(self.session, 0, u32(self.frame))
        self.send(self.frame, 1, u32(self.buffers[self.ring]["id"]))
        self.send(self.frame, 2, i32(0, 0, width, height))
        self.send(self.frame, 3)

    def abort_frame(self) -> None:
        """Drop the frame being captured."""
        if self.frame is not None:
            self.send(self.frame, 0)
            self.frame = None
            self.frame_state = None

    def finish_frame(self) -> None:
        """Handle the answer of the frame being captured and ask for the next one."""
        state, self.frame_state = self.frame_state, None
        self.send(self.frame, 0)
        self.frame = None
        if state == "ready":
            self.failures = 0
            self.write_frame()
            self.request_frame()
            return
        reason = state[1]
        if reason == "stopped":
            self.session_stopped = True
        elif reason == "buffer_constraints":
            return
        else:
            self.failures += 1
            if self.failures > MAX_FAILURES:
                raise RecorderError(f"the compositor keeps failing frames ({reason})")
            time.sleep(0.5)
            self.request_frame()

    def rebuild(self) -> None:
        """New buffers and a new file for a new picture size."""
        self.abort_frame()
        self.stop_helper()
        self.release_buffer()
        self.make_dmabufs()
        self.start_helper()
        self.dirty = False
        self.request_frame()

    def run(
        self, stop: threading.Event, pause: Optional[threading.Event] = None
    ) -> List[str]:
        """Record until ``stop`` is set, the last monitor goes away or the window closes.

        Args:
            stop: Set it to end the recording.
            pause: While it is set nothing is recorded. The files don't show the gap.

        Returns:
            The files written, one per picture size.

        Raises:
            RecorderError: The recording could not start or could not go on.
        """
        try:
            self.connect()
            self.rebuild()
            while not stop.is_set() and not self.session_stopped:
                self.pump(0.2)
                if pause is not None and pause.is_set() != bool(self.paused_since):
                    # The first frame has to go through before the first pause.
                    if self.paused_since or not self.first_ack_pending:
                        self.set_paused(pause.is_set())
                if self.paused_since:
                    continue
                if self.dirty and self.configured:
                    self.rebuild()
                    continue
                if self.frame_state is not None:
                    self.finish_frame()
            self.abort_frame()
            self.stop_helper()
        except BaseException:
            self.abort_helper()
            raise
        finally:
            try:
                self.release_buffer()
            finally:
                if self.wire is not None:
                    self.wire.close()
        return self.files
