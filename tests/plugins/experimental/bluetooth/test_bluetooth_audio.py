"""Tests: the sound path of the Bluetooth page, with a pretend sound server."""

from types import SimpleNamespace as NS

import pytest

from src.plugins.experimental.bluetooth import _bluetooth_audio as sound
from src.plugins.experimental.bluetooth._bluetooth_model import BtDevice

MAC = "AA:BB:CC:00:11:22"
KEY = "AA_BB_CC_00_11_22"


def profile(name, priority=1, available=1):
    return NS(name=name, priority=priority, available=available)


class Pulse:
    """A headset, the computer's speakers and its microphone."""

    def __init__(self, active="a2dp-sink", default=f"bluez_output.{KEY}.1", **sink):
        self.profiles = [
            profile("off", 0),
            profile("a2dp-sink-sbc", 18),
            profile("a2dp-sink", 20),
            profile("headset-head-unit-cvsd", 2),
            profile("headset-head-unit", 3),
        ]
        self.active = active
        self.default = default
        self.default_mic = "alsa_input.pci"
        self.muted = sink.get("mute", 0)
        self.volume = sink.get("volume", 0.5)
        self.codec = sink.get("codec", "aac")

    def server_info(self):
        return NS(default_sink_name=self.default, default_source_name=self.default_mic)

    def card_list(self):
        active = next(p for p in self.profiles if p.name == self.active)
        card = NS(
            name=f"bluez_card.{KEY}", profile_list=self.profiles, profile_active=active
        )
        return [NS(name="alsa_card.pci", profile_list=[], profile_active=None), card]

    def sink_list(self):
        sinks = [NS(name="alsa_output.pci", description="Speakers", proplist={})]
        if self.active != "off":
            sinks.append(
                NS(
                    name=f"bluez_output.{KEY}.1",
                    description="Buds",
                    proplist={"api.bluez5.codec": self.codec},
                    mute=self.muted,
                    volume=NS(values=[self.volume, self.volume]),
                )
            )
        return sinks

    def source_list(self):
        names = ["alsa_input.pci", f"bluez_output.{KEY}.1.monitor"]
        if self.active.startswith("headset"):
            names.append(f"bluez_input.{KEY}.0")
        return [NS(name=name) for name in names]

    def sink_default_set(self, name):
        self.default = name

    def source_default_set(self, name):
        self.default_mic = name

    def card_profile_set(self, _card, name):
        self.active = name

    def mute(self, _sink, muted):
        self.muted = muted

    def volume_set_all_chans(self, _sink, volume):
        self.volume = volume


def report(pulse, **kwargs):
    audio = sound.read_audio(pulse, [MAC])[MAC]
    return sound.diagnose("Buds", audio, **kwargs)


def values(result):
    return [(stop.name, stop.value, stop.state) for stop in result.stops]


@pytest.mark.parametrize(
    "name, mode",
    [
        ("a2dp-sink-aac", sound.MUSIC),
        ("a2dp_sink", sound.MUSIC),
        ("headset-head-unit-msbc", sound.CALLS),
        ("handsfree_head_unit", sound.CALLS),
        ("a2dp-source", ""),
        ("off", ""),
    ],
)
def test_profile_mode(name, mode):
    assert sound.profile_mode(name) == mode


def test_music():
    result = report(Pulse(), battery=80)
    assert (result.title, result.fix) == ("Buds", "")
    assert result.note == "Sound plays here · battery 80%"
    assert values(result) == [
        ("Device", "Linked", "ok"),
        ("Sound", "Here", "ok"),
        ("Quality", "AAC", "ok"),
    ]


def test_calls_mode_and_back():
    pulse = Pulse()
    assert sound.default_mic(pulse) == "alsa_input.pci"
    assert sound.set_mode(pulse, MAC, sound.CALLS)
    assert pulse.active == "headset-head-unit"  # the best one of its kind
    assert report(pulse).stops[2][2:] == ("Elsewhere", "warn")
    assert sound.use_here(pulse, MAC)
    pulse.codec = "msbc"
    assert values(report(pulse))[2:] == [
        ("Mic", "Here", "ok"),
        ("Quality", "Call HD", "warn"),
    ]
    assert sound.default_mic(pulse) == ""
    assert sound.set_mode(pulse, MAC, sound.MUSIC)
    assert pulse.active == "a2dp-sink"
    sound.restore_mic(pulse, "alsa_input.pci")
    assert pulse.default_mic == "alsa_input.pci"


def test_sound_elsewhere_is_no_red_fault():
    pulse = Pulse(default="alsa_output.pci")
    result = report(pulse)
    assert result.note == "Sound plays on Speakers"
    assert result.fix == sound.USE_HERE
    assert all(stop.state != sound.BAD for stop in result.stops)
    assert sound.use_here(pulse, MAC)
    assert report(pulse).fix == ""


@pytest.mark.parametrize("sink", [{"mute": 1}, {"volume": 0}])
def test_muted(sink):
    pulse = Pulse(**sink)
    assert report(pulse).fix == sound.UNMUTE
    assert sound.unmute(pulse, MAC)
    assert report(pulse).fix == ""


def test_no_output_waits_before_it_is_a_fault():
    pulse = Pulse(active="off", default="alsa_output.pci")
    assert report(pulse, waiting=True).stops[1].state == sound.WAIT
    result = report(pulse)
    assert (result.fix, result.stops[1].state) == (sound.RECONNECT, sound.BAD)
    assert not sound.use_here(pulse, MAC)


def test_a_device_without_calls_has_one_mode():
    pulse = Pulse()
    pulse.profiles = [profile("a2dp-sink"), profile("headset-head-unit", available=0)]
    assert sound.read_audio(pulse, [MAC])[MAC].modes == (sound.MUSIC,)
    assert not sound.set_mode(pulse, MAC, sound.CALLS)
    assert sound.read_audio(pulse, ["00:00:00:00:00:00"]) == {}


def test_the_card_shows_the_device_that_plays():
    def device(mac, name, icon="audio-headset", connected=True):
        return BtDevice(mac, mac, name, icon, True, connected, True, True)

    echo, buds = device("1", "Echo"), device("2", "Buds")
    mouse = device("3", "A mouse", "input-mouse")
    gone = device("4", "A", connected=False)
    everything = [echo, buds, mouse, gone]
    assert sound.pick_shown(everything, {}) is buds
    assert sound.pick_shown(everything, {}, "1") is echo
    playing = {"1": sound.Audio(is_default=True)}
    assert sound.pick_shown(everything, playing, "2") is echo
    assert sound.pick_shown([mouse, gone], {}) is None
