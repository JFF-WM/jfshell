"""Follows who uses the microphone, from the sound server's own events."""

import os
import threading
from typing import Any, Callable, List, Sequence

from src.plugins.essential.dock_taskbar._audio import owning_pid, process_parents
from ._model import Listening, listeners

RETRY_SECONDS = 5
READ_AGAIN_SECONDS = 30


class MicrophoneWatch:
    """``on_change(list of Listening)`` is called from a thread of its own."""

    def __init__(
        self, on_change: Callable[[List[Listening]], None], ignored: Sequence[str]
    ):
        self._on_change = on_change
        self._ignored = ignored
        self._stop = threading.Event()
        threading.Thread(
            target=self._run, name="live-spot-microphone", daemon=True
        ).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            import pulsectl
        except ImportError:
            return

        def wake(_event: Any) -> None:
            raise pulsectl.PulseLoopStop

        while not self._stop.is_set():
            try:
                with pulsectl.Pulse("jfshell-live-spot") as pulse:
                    pulse.event_mask_set("source_output", "source")
                    pulse.event_callback_set(wake)
                    while not self._stop.is_set():
                        self._on_change(self._read(pulse))
                        # An event can be missed while reading, hence the limit.
                        pulse.event_listen(timeout=READ_AGAIN_SECONDS)
            except Exception:
                self._on_change([])
            self._stop.wait(RETRY_SECONDS)

    def _read(self, pulse: Any) -> List[Listening]:
        streams = [
            {
                "app": stream.proplist.get("application.name", ""),
                "binary": stream.proplist.get("application.process.binary", ""),
                "pid": int(stream.proplist.get("application.process.id") or 0),
                "source": stream.source,
                "paused": bool(getattr(stream, "corked", False)),
            }
            for stream in pulse.source_output_list()
        ]
        if not streams:
            return []
        sources = {
            source.index: {
                "monitor": source.proplist.get("device.class") == "monitor"
                or source.name.endswith(".monitor"),
                "muted": bool(source.mute),
            }
            for source in pulse.source_list()
        }
        parents = process_parents()
        own = [s["pid"] for s in streams if owning_pid(s["pid"], {os.getpid()}, parents)]
        return listeners(streams, sources, self._ignored, own)


def set_muted(source: int, muted: bool) -> None:
    """Blocks for a moment: not for the GTK thread."""
    import pulsectl

    with pulsectl.Pulse("jfshell-live-spot-mute") as pulse:
        found = next((s for s in pulse.source_list() if s.index == source), None)
        if found is not None:
            pulse.mute(found, muted)
