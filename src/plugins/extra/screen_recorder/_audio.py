"""Audio sources of the screen recorder plugin.

Lists what PulseAudio (or PipeWire, through pipewire-pulse) can record, as
``(label, source name)`` pairs. ``jff-desktop-encode`` opens the chosen source
with ffmpeg's ``pulse`` input, so the names are the ones ``pactl list sources
short`` shows. ``None`` stands for no audio. Every output (speakers, headset,
Bluetooth speaker) is listed by its own name; recording one records what is played
on it, through the monitor source that the sound server makes for it.
"""

from typing import List, Optional, Tuple

from src.shared.i18n import tr



NO_AUDIO = tr("No audio")
DESKTOP_AUDIO = tr("Desktop audio (default output)")
MICROPHONE = tr("Microphone (default input)")
DEFAULT_SOURCE = "default"
MONITOR_SUFFIX = ".monitor"

Choice = Tuple[str, Optional[str]]


def build_audio_choices(
    sources: List[Tuple[str, str]],
    sinks: List[Tuple[str, str, str]],
    default_sink: Optional[str],
) -> List[Choice]:
    """The entries of the audio dropdown.

    Args:
        sources: ``(name, description)`` of every source the sound server has.
        sinks: ``(name, description, monitor source name)`` of every output.
        default_sink: Name of the default output, None when there is none.

    Returns:
        ``(label, source name)`` pairs: no audio, the sound of the desktop (the
        monitor of the default output), the default microphone, every output by
        its name (what is played on it) and every real input (not a monitor).
    """
    monitors = {name: monitor for name, _, monitor in sinks if monitor}
    choices: List[Choice] = [(NO_AUDIO, None)]
    if default_sink:
        choices.append(
            (DESKTOP_AUDIO, monitors.get(default_sink) or default_sink + MONITOR_SUFFIX)
        )
    choices.append((MICROPHONE, DEFAULT_SOURCE))
    seen = {DEFAULT_SOURCE}
    for name, description, monitor in sinks:
        source = monitor or (name + MONITOR_SUFFIX if name else "")
        if source and source not in seen:
            seen.add(source)
            choices.append(
                (tr("Output: {description}", description=description or name), source)
            )
    for name, description in sources:
        if not name or name.endswith(MONITOR_SUFFIX) or name in seen:
            continue
        seen.add(name)
        choices.append(
            (tr("Input: {description}", description=description or name), name)
        )
    return choices


def split_choices(choices: List[Choice]) -> Tuple[List[Choice], List[Choice]]:
    """What the computer plays, and the microphones.

    Args:
        choices: What ``build_audio_choices`` gave, then the applications.

    Returns:
        Two lists without "no audio", with the prefixes of the labels taken off.
    """
    computer: List[Choice] = []
    microphones: List[Choice] = []
    for label, name in choices:
        if name is None:
            continue
        if label == DESKTOP_AUDIO:
            computer.append((tr("Everything you hear"), name))
        elif label == MICROPHONE:
            microphones.append((tr("Default microphone"), name))
        elif label.startswith("Input: "):
            microphones.append((label.removeprefix("Input: "), name))
        elif label.startswith("Output: "):
            # The default output is listed twice, once as "everything".
            if name not in [known for _, known in computer]:
                computer.append((label.removeprefix("Output: "), name))
        else:
            computer.append((label.removeprefix("App: "), name))
    return computer, microphones


def default_audio(setting: object, choices: List[Choice]) -> Optional[str]:
    """The source a configuration value stands for.

    Args:
        setting: ``""`` for no audio, ``"desktop"``, ``"mic"`` or a source name.
        choices: What ``build_audio_choices`` gave.

    Returns:
        The source name, None when the value is empty or no such source is there.
    """
    token = str(setting or "").strip()
    if token == "desktop":
        return next((name for label, name in choices if label == DESKTOP_AUDIO), None)
    if token == "mic":
        return DEFAULT_SOURCE
    return token if token and any(name == token for _, name in choices) else None


def list_audio_choices() -> List[Choice]:
    """Ask the sound server for the sources.

    Returns:
        The entries of the audio dropdown.

    Raises:
        Exception: The sound server can't be reached or pulsectl is missing.
    """
    import pulsectl

    with pulsectl.Pulse("jfshell-screen-recorder") as pulse:
        default_sink = pulse.server_info().default_sink_name
        sinks = [
            (sink.name, sink.description, sink.monitor_source_name)
            for sink in pulse.sink_list()
        ]
        sources = [(src.name, src.description) for src in pulse.source_list()]
    return build_audio_choices(sources, sinks, default_sink)
