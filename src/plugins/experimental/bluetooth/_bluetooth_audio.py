"""Sound side of the Bluetooth page: where it plays, the mode and the quality.

``read_audio`` and the functions after it use an open ``pulsectl.Pulse``, which
works with PulseAudio and PipeWire. The rest is pure.
"""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from src.shared.i18n import tr



MUSIC = "music"
CALLS = "calls"

OK = "ok"
WARN = "warn"
BAD = "bad"
WAIT = "wait"

# What the button of the card does
USE_HERE = "use"
UNMUTE = "unmute"
RECONNECT = "reconnect"

_MUSIC_PROFILES = ("a2dp-sink", "a2dp-duplex", "bap-sink")
_CALL_PROFILES = ("headset-head-unit", "handsfree-head-unit", "bap-duplex")
_CODEC_KEYS = ("api.bluez5.codec", "bluetooth.codec")
_CODEC_NAMES = {
    "aptx": "aptX",
    "aptx_hd": "aptX HD",
    "aptx_ll": "aptX LL",
    "sbc_xq": "SBC XQ",
    "opus_05": "Opus",
}
_WIDE_CALL_CODECS = ("msbc", "lc3_swb", "lc3")


@dataclass(frozen=True)
class Audio:
    """The sound of one connected device."""

    modes: Tuple[str, ...] = ()
    mode: str = ""
    codec: str = ""
    sink: str = ""
    is_default: bool = False
    muted: bool = False
    mic: str = ""
    mic_is_default: bool = False
    # Name of the output in use, wherever it is
    playing_on: str = ""


class Stop(NamedTuple):
    """One step of the path."""

    name: str
    icon: str
    value: str
    state: str


class Report(NamedTuple):
    title: str
    note: str
    stops: Tuple[Stop, ...]
    fix: str = ""
    fix_label: str = ""


# ---------------------------------------------------------------------- pure


def profile_mode(name: str) -> str:
    """``MUSIC``, ``CALLS`` or "" for a profile of a sound card."""
    name = name.lower().replace("_", "-")
    if name.startswith(_MUSIC_PROFILES):
        return MUSIC
    return CALLS if name.startswith(_CALL_PROFILES) else ""


def codec_label(codec: str, mode: str) -> str:
    """Short name for the quality step."""
    codec = codec.lower()
    if mode == CALLS:
        return tr("Call HD") if codec in _WIDE_CALL_CODECS else tr("Call")
    return _CODEC_NAMES.get(codec, codec.upper().replace("_", " "))


def diagnose(
    name: str,
    audio: Audio,
    battery: Optional[int] = None,
    icon: str = "audio-headphones-symbolic",
    waiting: bool = False,
) -> Report:
    """The steps of the sound up to the device, and the first one that fails.

    Args:
        waiting: The device has just connected or is changing mode, so an output
            that is not there yet is no fault.
    """
    device = Stop(tr("Device"), icon, tr("Linked"), OK)
    charge = tr(" · battery {battery}%", battery=battery) if battery is not None else ""
    if not audio.sink:
        state = WAIT if waiting else BAD
        value = "…" if waiting else tr("None")
        stops = (
            device,
            Stop(tr("Sound"), "audio-volume-high-symbolic", value, state),
            Stop(tr("Quality"), "tabler-music-symbolic", "–", WAIT),
        )
        if waiting:
            return Report(name, tr("Preparing the sound{charge}", charge=charge), stops)
        return Report(
            tr("{name} has no sound output", name=name),
            tr("It is connected, but the computer can't send sound to it"),
            stops,
            RECONNECT,
            tr("Reconnect"),
        )

    title, note, fix, fix_label = name, tr("Sound plays here"), "", ""
    if audio.mode == CALLS:
        note = tr("Ready for calls")
    sound = Stop(tr("Sound"), "audio-volume-high-symbolic", tr("Here"), OK)
    mic = Stop(tr("Mic"), "audio-input-microphone-symbolic", tr("Here"), OK)
    if audio.mode == CALLS and not audio.mic:
        mic = mic._replace(value=tr("Missing"), state=WARN)
        note = tr("Its microphone did not show up")
    elif audio.mode == CALLS and not audio.mic_is_default:
        mic = mic._replace(value=tr("Elsewhere"), state=WARN)
        note = tr("Another microphone is in use")
        fix, fix_label = USE_HERE, tr("Use this one")
    if not audio.is_default:
        sound = sound._replace(value=tr("Elsewhere"), state=WARN)
        note = tr(
            "Sound plays on {playing_on}",
            playing_on=audio.playing_on or tr("another device"),
        )
        fix, fix_label = USE_HERE, tr("Play here")
    elif audio.muted:
        sound = sound._replace(
            icon="audio-volume-muted-symbolic", value=tr("Muted"), state=WARN
        )
        note = tr("The sound is muted")
        fix, fix_label = UNMUTE, tr("Unmute")

    quality = Stop(
        tr("Quality"),
        "tabler-music-symbolic",
        codec_label(audio.codec, audio.mode) or "–",
        WARN if audio.mode == CALLS else OK,
    )
    stops = (device, sound) + ((mic,) if audio.mode == CALLS else ()) + (quality,)
    return Report(title, note + charge, stops, fix, fix_label)


def pick_shown(
    devices: Iterable[Any], audio: Dict[str, Audio], chosen: str = ""
) -> Optional[Any]:
    """The connected sound device for the card: the one that plays, then one
    with its sound ready, then the one used last (``chosen``, a MAC address)."""
    candidates = [
        d for d in devices if d.connected and (d.is_audio or audio.get(d.mac, Audio()).modes)
    ]
    candidates.sort(
        key=lambda d: (
            not audio.get(d.mac, Audio()).is_default,
            not audio.get(d.mac, Audio()).sink,
            d.mac != chosen,
            d.name.lower(),
        )
    )
    return candidates[0] if candidates else None


# ------------------------------------------------------------------ pulsectl


def _belongs(name: str, mac: str) -> bool:
    return name.startswith("bluez_") and mac.upper().replace(":", "_") in name.upper()


def _card_of(pulse, mac: str):
    return next((c for c in pulse.card_list() if _belongs(c.name, mac)), None)


def _sink_of(pulse, mac: str):
    return next((s for s in pulse.sink_list() if _belongs(s.name, mac)), None)


def _mic_of(pulse, mac: str):
    return next(
        (
            s
            for s in pulse.source_list()
            if _belongs(s.name, mac) and not s.name.endswith(".monitor")
        ),
        None,
    )


def _usable(card) -> List[Any]:
    return [p for p in card.profile_list if getattr(p, "available", 1) != 0]


def read_audio(pulse, macs: Iterable[str]) -> Dict[str, Audio]:
    """The sound state of each connected device with a sound card."""
    server = pulse.server_info()
    default = next(
        (s for s in pulse.sink_list() if s.name == server.default_sink_name), None
    )
    found = {}
    for mac in macs:
        card = _card_of(pulse, mac)
        sink = _sink_of(pulse, mac)
        if card is None and sink is None:
            continue
        mode, modes = "", ()
        if card is not None:
            usable = {profile_mode(p.name) for p in _usable(card)}
            modes = tuple(m for m in (MUSIC, CALLS) if m in usable)
            mode = profile_mode(card.profile_active.name) if card.profile_active else ""
        mic = _mic_of(pulse, mac)
        props = sink.proplist if sink is not None else {}
        found[mac] = Audio(
            modes=modes,
            mode=mode,
            codec=next((props[key] for key in _CODEC_KEYS if props.get(key)), ""),
            sink=sink.name if sink is not None else "",
            is_default=sink is not None and sink.name == server.default_sink_name,
            muted=sink is not None
            and bool(sink.mute or max(sink.volume.values, default=1) <= 0),
            mic=mic.name if mic is not None else "",
            mic_is_default=mic is not None and mic.name == server.default_source_name,
            playing_on=default.description if default is not None else "",
        )
    return found


def use_here(pulse, mac: str) -> bool:
    """Sends the sound to the device, and takes its microphone in calls mode."""
    sink = _sink_of(pulse, mac)
    if sink is None:
        return False
    pulse.sink_default_set(sink.name)
    card = _card_of(pulse, mac)
    active = card.profile_active.name if card and card.profile_active else ""
    mic = _mic_of(pulse, mac)
    if profile_mode(active) == CALLS and mic is not None:
        pulse.source_default_set(mic.name)
    return True


def unmute(pulse, mac: str) -> bool:
    sink = _sink_of(pulse, mac)
    if sink is None:
        return False
    pulse.mute(sink, False)
    if max(sink.volume.values, default=1) <= 0:
        pulse.volume_set_all_chans(sink, 0.3)
    return True


def set_mode(pulse, mac: str, mode: str) -> bool:
    """Switches to the best profile of ``mode``."""
    card = _card_of(pulse, mac)
    if card is None:
        return False
    fitting = [p for p in _usable(card) if profile_mode(p.name) == mode]
    if not fitting:
        return False
    best = max(fitting, key=lambda p: getattr(p, "priority", 0))
    pulse.card_profile_set(card, best.name)
    return True


def default_mic(pulse) -> str:
    """The microphone in use, "" when it belongs to a Bluetooth device."""
    name = pulse.server_info().default_source_name or ""
    return "" if name.startswith("bluez_") else name


def restore_mic(pulse, name: str) -> None:
    """Goes back to the microphone used before the calls mode, if it is there."""
    if any(source.name == name for source in pulse.source_list()):
        pulse.source_default_set(name)
