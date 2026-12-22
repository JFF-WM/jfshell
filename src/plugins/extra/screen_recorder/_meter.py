"""How loud each chosen source is right now, for the bars of the popover.

``parec`` listens, in a process of its own. pulsectl can measure a source too, but
crashes now and then while it does, and would take the panel with it.
"""

import array
import subprocess
import threading
from typing import Any, Callable, Dict, List, Optional

from ._app_audio import APP_PREFIX, parse_token
from ._audio import DEFAULT_SOURCE
from ._stage import level_of

RATE = 8000
CHUNK_BYTES = RATE // 20 * 2  # 50 ms of 16 bit samples
RETRY_SECONDS = 1.0
FULL_SCALE = 32768


def stream_of(pid: int) -> Optional[int]:
    """The sound server's number of a stream that a process plays."""
    import pulsectl

    with pulsectl.Pulse("jfshell-screen-recorder-meter") as pulse:
        for stream in pulse.sink_input_list():
            if stream.proplist.get("application.process.id") == str(pid):
                return stream.index
    return None


def listen_command(
    token: str, find_stream: Callable[[int], Optional[int]] = stream_of
) -> Optional[List[str]]:
    """The command that prints the samples of an audio choice, None when an
    application no longer plays."""
    command = ["parec", "--raw", "--format=s16le", f"--rate={RATE}", "--channels=1"]
    command += ["--latency-msec=50", "--client-name=jfshell-screen-recorder-meter"]
    if token.startswith(APP_PREFIX):
        stream = find_stream(parse_token(token)[0])
        return None if stream is None else command + [f"--monitor-stream={stream}"]
    # Without a device it is the default microphone.
    return command if token == DEFAULT_SOURCE else command + [f"--device={token}"]


def peak_of(data: bytes) -> float:
    """The loudest sample (0..1) of 16 bit samples."""
    samples = array.array("h", data[: len(data) & ~1])
    return max(max(samples), -min(samples)) / FULL_SCALE if samples else 0.0


class Listener:
    """One source, listened to in a thread until ``stop``."""

    def __init__(
        self,
        token: str,
        on_level: Callable[[float], None],
        spawn: Callable[..., Any] = subprocess.Popen,
        command: Callable[[str], Optional[List[str]]] = listen_command,
    ) -> None:
        self.token = token
        self.on_level = on_level
        self.spawn = spawn
        self.command = command
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.process: Any = None
        threading.Thread(target=self.run, daemon=True).start()

    def stop(self) -> None:
        with self.lock:
            self.stopping.set()
            if self.process is not None:
                self.process.terminate()

    def run(self) -> None:
        """The thread. A source that goes away is tried again."""
        while not self.stopping.is_set():
            try:
                self.listen()
            except Exception:
                # Only a picture of the sound: a recording does not depend on it.
                pass
            if not self.stopping.is_set():
                self.on_level(0.0)
            self.stopping.wait(RETRY_SECONDS)

    def listen(self) -> None:
        command = self.command(self.token)
        if command is None:
            return
        with self.lock:
            if self.stopping.is_set():
                return
            self.process = self.spawn(
                command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
        with self.process as process:
            while data := process.stdout.read(CHUNK_BYTES):
                if self.stopping.is_set():
                    break
                self.on_level(level_of(peak_of(data)))
            process.terminate()


class Meter:
    """Listens to the chosen sources while it is started.

    Only the sources given to ``listen`` are opened, so a microphone that is
    switched off is never touched.
    """

    def __init__(
        self,
        on_level: Callable[[str, float], None],
        listener: Callable[[str, Callable[[float], None]], Any] = Listener,
    ) -> None:
        """
        Args:
            on_level: Called from a thread with a name of ``listen`` and 0..1.
        """
        self.on_level = on_level
        self.listener = listener
        self.sources: Dict[str, str] = {}
        self.listeners: Dict[str, Any] = {}
        self.started = False

    def listen(self, sources: Dict[str, str]) -> None:
        """Choose what to listen to: ``{name: audio choice}``."""
        self.sources = dict(sources)
        self._update()

    def start(self) -> None:
        self.started = True
        self._update()

    def stop(self) -> None:
        self.started = False
        self._update()

    def _update(self) -> None:
        wanted = self.sources if self.started else {}
        for name, listener in list(self.listeners.items()):
            if wanted.get(name) != listener.token:
                self.listeners.pop(name).stop()
        for name, token in wanted.items():
            if name not in self.listeners:
                self.listeners[name] = self.listener(
                    token, lambda level, name=name: self.on_level(name, level)
                )
