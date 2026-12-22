from src.plugins.extra.screen_recorder._audio import (
    DESKTOP_AUDIO,
    MICROPHONE,
    NO_AUDIO,
    build_audio_choices,
    split_choices,
    default_audio,
)

SINK = "bluez_output.B4_B7_42_F7_9B_AD.1"
SINKS = [
    (SINK, "Echo Dot-KLN", SINK + ".monitor"),
    (
        "alsa_output.pci.iec958",
        "Starship/Matisse HD Audio Controller",
        "alsa_output.pci.iec958.monitor",
    ),
]
SOURCES = [
    (SINK + ".monitor", "Monitor of Echo Dot-KLN"),
    ("alsa_input.usb.mono", "fifine Headset Mono"),
    ("alsa_input.usb.mono", "fifine Headset Mono again"),
    ("", "Nameless"),
]


def test_choices_start_with_no_audio_desktop_and_microphone():
    choices = build_audio_choices(SOURCES, SINKS, SINK)
    assert choices[:3] == [
        (NO_AUDIO, None),
        (DESKTOP_AUDIO, SINK + ".monitor"),
        (MICROPHONE, "default"),
    ]


def test_every_output_is_listed_by_its_own_name():
    choices = build_audio_choices(SOURCES, SINKS, SINK)
    assert ("Output: Echo Dot-KLN", SINK + ".monitor") in choices
    assert (
        "Output: Starship/Matisse HD Audio Controller",
        "alsa_output.pci.iec958.monitor",
    ) in choices


def test_inputs_exclude_monitors_and_repeats():
    choices = build_audio_choices(SOURCES, SINKS, SINK)
    inputs = [c for c in choices if c[0].startswith("Input: ")]
    assert inputs == [("Input: fifine Headset Mono", "alsa_input.usb.mono")]


def test_choices_without_a_default_output_have_no_desktop_entry():
    choices = build_audio_choices([], [], None)
    assert choices == [(NO_AUDIO, None), (MICROPHONE, "default")]


def test_desktop_entry_falls_back_to_the_sink_name_plus_monitor():
    choices = build_audio_choices([], [], "some_sink")
    assert choices[1] == (DESKTOP_AUDIO, "some_sink.monitor")


def test_output_without_a_description_is_labelled_by_its_name():
    choices = build_audio_choices([], [("x", "", "x.monitor")], None)
    assert choices[-1] == ("Output: x", "x.monitor")


def test_default_audio_resolves_the_tokens_and_names():
    choices = build_audio_choices(SOURCES, SINKS, SINK)
    assert default_audio("", choices) is None
    assert default_audio(None, choices) is None
    assert default_audio("desktop", choices) == SINK + ".monitor"
    assert default_audio("mic", choices) == "default"
    assert default_audio("alsa_input.usb.mono", choices) == "alsa_input.usb.mono"
    assert default_audio("gone", choices) is None


def test_default_audio_desktop_needs_a_default_output():
    assert default_audio("desktop", build_audio_choices([], [], None)) is None


def test_split_choices_gives_the_computer_and_the_microphones():
    choices = build_audio_choices(
        [("mic1", "Webcam"), ("spk.monitor", "Monitor of Speakers")],
        [("spk", "Speakers", "spk.monitor"), ("bt", "Headset", "bt.monitor")],
        "spk",
    ) + [("App: Firefox - Song", "app:7:Firefox")]
    computer, microphones = split_choices(choices)
    assert computer == [
        ("Everything you hear", "spk.monitor"),
        ("Headset", "bt.monitor"),
        ("Firefox - Song", "app:7:Firefox"),
    ]
    assert microphones == [("Default microphone", "default"), ("Webcam", "mic1")]
    assert split_choices([]) == ([], [])
