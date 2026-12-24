"""Record the sound of an application, or several sounds as one, through PipeWire.

``AppCapture`` makes a silent output (a null sink) for the recording and links a
copy of the application's streams into it with ``pw-link``, or of the sources to
mix, such as an output and the microphone. The application keeps
playing where it was. ``jff-desktop-encode`` records the monitor of that sink.
The sound server knows processes, not windows, so the unit is an application.
"""

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union



from src.shared.i18n import tr

from ._audio import DEFAULT_SOURCE, MONITOR_SUFFIX
from ._recording import RecorderError

APP_PREFIX = "app:"
SINK_PREFIX = "jfshell_rec_"
TOOLS = ("pw-dump", "pw-link")
RELINK_SECONDS = 0.5
TOOL_TIMEOUT = 5
NODE = "PipeWire:Interface:Node"
PORT = "PipeWire:Interface:Port"
LINK = "PipeWire:Interface:Link"
CLIENT = "PipeWire:Interface:Client"

Run = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class Stream:
    """One stream an application plays.

    Attributes:
        node: PipeWire id of the stream's node.
        app: Name of the application.
        pid: Its process, 0 when unknown.
        title: What it says it is playing.
    """

    node: int
    app: str
    pid: int
    title: str


def _props(item: Dict[str, Any]) -> Dict[str, Any]:
    return (item.get("info") or {}).get("props") or {}


def _number(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def playback_streams(objects: List[Dict[str, Any]]) -> List[Stream]:
    """The streams that play audio, from what ``pw-dump`` lists.

    Args:
        objects: Parsed output of ``pw-dump``.

    Returns:
        The streams, in the order listed. A native PipeWire client (mpv) may
        name its process only on the client object, so that is looked at too.
    """
    clients = {o.get("id"): _props(o) for o in objects if o.get("type") == CLIENT}
    streams = []
    for item in objects:
        props = _props(item)
        if item.get("type") != NODE:
            continue
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        client = clients.get(_number(props.get("client.id")), {})
        pid = (
            _number(props.get("application.process.id"))
            or _number(client.get("application.process.id"))
            or _number(client.get("pipewire.sec.pid"))
        )
        app = str(
            props.get("application.name")
            or client.get("application.name")
            or props.get("node.name")
            or "unknown"
        )
        streams.append(
            Stream(
                _number(item.get("id")), app, pid, str(props.get("media.name") or "")
            )
        )
    return streams


def app_token(stream: Stream) -> str:
    """The audio source value that stands for the application of ``stream``."""
    return f"{APP_PREFIX}{stream.pid}:{stream.app}"


def parse_token(token: str) -> Tuple[int, str]:
    """Process id and application name of an ``app_token``."""
    pid, _, app = token[len(APP_PREFIX) :].partition(":")
    return _number(pid), app


def app_choices(streams: List[Stream]) -> List[Tuple[str, Optional[str]]]:
    """One ``(label, token)`` entry per application process that has a stream."""
    first: Dict[str, Stream] = {}
    for stream in streams:
        first.setdefault(app_token(stream), stream)
    labels = {
        token: tr("App: {app}", app=s.app) + (f" - {s.title}" if s.title else "")
        for token, s in first.items()
    }
    repeated = list(labels.values())
    return [
        (
            f"{label} ({first[token].pid})" if repeated.count(label) > 1 else label,
            token,
        )
        for token, label in labels.items()
    ]


def parent_pid(pid: int) -> int:
    """Parent of a process, 0 when it can't be read."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            return int(f.read().rsplit(b")", 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return 0


def window_audio(
    window_pid: object,
    choices: List[Tuple[str, Optional[str]]],
    parent: Callable[[int], int] = parent_pid,
) -> Optional[str]:
    """The application entry that belongs to a window, if one can be told.

    Args:
        window_pid: Process of the window.
        choices: Entries of the audio dropdown.
        parent: Gives the parent of a process.

    Returns:
        The token whose process is the window's or a descendant of it, else None.
    """
    wanted = _number(window_pid)
    if wanted <= 1:
        return None
    for _, token in choices:
        if not token or not token.startswith(APP_PREFIX):
            continue
        pid = parse_token(token)[0]
        while pid > 1:
            if pid == wanted:
                return token
            pid = parent(pid)
    return None


def source_nodes(objects: List[Dict[str, Any]], token: str) -> Set[int]:
    """PipeWire nodes whose output is the sound of an audio choice.

    Args:
        objects: Parsed output of ``pw-dump``.
        token: An ``app_token``, or a source name as the sound server lists it. The
            monitor of an output is named after the output, plus ``.monitor``.
    """
    if token.startswith(APP_PREFIX):
        pid, app = parse_token(token)
        return {
            s.node for s in playback_streams(objects) if s.pid == pid and s.app == app
        }
    name = token.removesuffix(MONITOR_SUFFIX)
    return {
        _number(o.get("id"))
        for o in objects
        if o.get("type") == NODE and _props(o).get("node.name") == name
    }


def wanted_links(
    objects: List[Dict[str, Any]], token: str, sink: str
) -> List[Tuple[int, int]]:
    """The ``(output port, input port)`` links still missing for a capture.

    Args:
        objects: Parsed output of ``pw-dump``.
        token: The application or the source to copy.
        sink: ``node.name`` of the recording sink.

    Returns:
        Links to make. Left and right go to their side, anything else to both.
    """
    sources = source_nodes(objects, token)
    target = next(
        (
            o.get("id")
            for o in objects
            if o.get("type") == NODE and _props(o).get("node.name") == sink
        ),
        None,
    )
    inputs: Dict[str, int] = {}
    outputs: List[Tuple[str, int]] = []
    linked: Set[Tuple[int, int]] = set()
    for item in objects:
        info = item.get("info") or {}
        if item.get("type") == LINK:
            linked.add(
                (
                    _number(info.get("output-port-id")),
                    _number(info.get("input-port-id")),
                )
            )
        if item.get("type") != PORT:
            continue
        props = _props(item)
        node = _number(props.get("node.id"))
        channel = str(props.get("audio.channel") or "MONO")
        if node == target and info.get("direction") == "input":
            inputs[channel] = _number(item.get("id"))
        elif node in sources and info.get("direction") == "output":
            outputs.append((channel, _number(item.get("id"))))
    links = []
    for channel, port in outputs:
        if channel in inputs:
            sides = [channel]
        elif channel.endswith(("L", "R")):
            sides = ["F" + channel[-1]]
        else:
            sides = list(inputs)
        links.extend((port, inputs[s]) for s in sides if s in inputs)
    return [link for link in links if link not in linked]


def tools_available(which: Callable[[str], Optional[str]] = shutil.which) -> bool:
    """True when the PipeWire tools that application audio needs are there."""
    return all(which(tool) for tool in TOOLS)


def parse_objects(text: str) -> List[Dict[str, Any]]:
    """The objects ``pw-dump`` printed. When something changes while it runs it
    prints another list, with what is new or different."""
    decoder = json.JSONDecoder()
    objects: Dict[Any, Dict[str, Any]] = {}
    text = text.strip()
    while text:
        found, end = decoder.raw_decode(text)
        objects.update({item.get("id"): item for item in found})
        text = text[end:].lstrip()
    # An object that went away is only its id.
    return [item for item in objects.values() if item.get("info", True) is not None]


def dump_objects(run: Run = subprocess.run) -> List[Dict[str, Any]]:
    """Ask PipeWire for its objects.

    Raises:
        RecorderError: ``pw-dump`` failed or printed something else than JSON.
    """
    try:
        result = run(["pw-dump"], capture_output=True, text=True, timeout=TOOL_TIMEOUT)
        if result.returncode != 0:
            raise RecorderError(f"pw-dump failed: {(result.stderr or '').strip()}")
        return parse_objects(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as err:
        raise RecorderError(f"pw-dump failed: {err}") from None


def list_app_choices() -> List[Tuple[str, Optional[str]]]:
    """The application entries of the audio dropdown, none without PipeWire."""
    if not tools_available():
        return []
    return app_choices(playback_streams(dump_objects()))


def stale_modules(
    modules: List[Any], alive: Callable[[int], bool], own_pid: int
) -> List[int]:
    """Recording sinks left behind by a panel that is gone (or by this one)."""
    found = []
    for module in modules:
        match = re.search(rf"sink_name={SINK_PREFIX}(\d+)", module.argument or "")
        if match and (int(match[1]) == own_pid or not alive(int(match[1]))):
            found.append(module.index)
    return found


def _pulse() -> Any:
    import pulsectl

    return pulsectl.Pulse("jfshell-screen-recorder")


class AppCapture:
    """The recording sink of one or more audio choices, as a context manager.

    Entering gives the name of the source to record.
    """

    def __init__(
        self,
        token: Union[str, Sequence[str]],
        logger: Any,
        run: Run = subprocess.run,
        pulse: Callable[[], Any] = _pulse,
    ) -> None:
        self.tokens = [token] if isinstance(token, str) else list(token)
        self.logger = logger
        self.run = run
        self.pulse = pulse
        self.sink = f"{SINK_PREFIX}{os.getpid()}"
        self.module: Optional[int] = None
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def link(self) -> None:
        """Link what is not linked yet; a new video often means a new stream."""
        objects = dump_objects(self.run)
        links = [
            link
            for token in self.tokens
            for link in wanted_links(objects, token, self.sink)
        ]
        for output, target in dict.fromkeys(links):
            self.run(
                ["pw-link", str(output), str(target)],
                capture_output=True,
                text=True,
                timeout=TOOL_TIMEOUT,
            )

    def watch(self) -> None:
        """Worker thread: keep linking until the recording ends."""
        while not self.stop.wait(RELINK_SECONDS):
            try:
                self.link()
            except Exception as err:
                self.logger.error(f"Screen recorder: app audio: {err}")

    def __enter__(self) -> str:
        try:
            with self.pulse() as pulse:
                for index in stale_modules(
                    pulse.module_list(),
                    lambda pid: os.path.exists(f"/proc/{pid}"),
                    os.getpid(),
                ):
                    pulse.module_unload(index)
                if DEFAULT_SOURCE in self.tokens:
                    microphone = pulse.server_info().default_source_name
                    self.tokens = [
                        microphone if token == DEFAULT_SOURCE else token
                        for token in self.tokens
                    ]
                self.module = pulse.module_load(
                    "module-null-sink",
                    f"sink_name={self.sink} channel_map=front-left,front-right "
                    "sink_properties=device.description=jfshell-recorder",
                )
            self.link()
        except Exception as err:
            self.__exit__()
            raise RecorderError(f"can't capture the audio: {err}")
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()
        return f"{self.sink}.monitor"

    def __exit__(self, *_: Any) -> None:
        self.stop.set()
        if self.thread is not None:
            self.thread.join()
            self.thread = None
        if self.module is None:
            return
        try:
            with self.pulse() as pulse:
                pulse.module_unload(self.module)
        except Exception as err:
            self.logger.error(f"Screen recorder: can't remove {self.sink}: {err}")
        self.module = None
