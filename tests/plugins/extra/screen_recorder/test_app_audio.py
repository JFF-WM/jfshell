import json
import subprocess
from types import SimpleNamespace

from src.plugins.extra.screen_recorder._app_audio import (
    CLIENT,
    LINK,
    NODE,
    PORT,
    AppCapture,
    app_choices,
    playback_streams,
    stale_modules,
    wanted_links,
    window_audio,
)


def obj(kind, ident, props=None, **info):
    return {"id": ident, "type": kind, "info": {"props": props or {}, **info}}


def stream(ident, app, **props):
    props.update({"media.class": "Stream/Output/Audio", "application.name": app})
    return obj(NODE, ident, props)


def port(ident, node, channel, direction):
    props = {"node.id": node, "audio.channel": channel}
    return obj(PORT, ident, props, direction=direction)


def graph(sink):
    return [
        obj(CLIENT, 5, {"pipewire.sec.pid": 700}),
        stream(10, "mpv", **{"client.id": 5, "media.name": "film"}),
        stream(11, "Firefox", **{"application.process.id": "900"}),
        obj(NODE, 20, {"node.name": sink}),
        port(21, 20, "FL", "input"),
        port(22, 20, "FR", "input"),
        port(31, 11, "FL", "output"),
        port(32, 11, "FR", "output"),
        port(41, 10, "MONO", "output"),
    ]


def test_the_pid_of_a_native_client_comes_from_its_client():
    assert [(s.app, s.pid) for s in playback_streams(graph("s"))] == [
        ("mpv", 700),
        ("Firefox", 900),
    ]


def test_one_entry_per_process_and_equal_labels_get_the_pid():
    objects = [
        stream(i, "mpv", **{"application.process.id": pid, "media.name": "film"})
        for i, pid in ((1, 7), (2, 7), (3, 8))
    ]
    assert app_choices(playback_streams(objects)) == [
        ("App: mpv - film (7)", "app:7:mpv"),
        ("App: mpv - film (8)", "app:8:mpv"),
    ]


def test_only_the_chosen_application_is_linked():
    assert wanted_links(graph("s"), "app:900:Firefox", "s") == [(31, 21), (32, 22)]


def test_mono_goes_to_both_sides():
    assert wanted_links(graph("s"), "app:700:mpv", "s") == [(41, 21), (41, 22)]


def test_existing_links_are_not_made_again():
    objects = graph("s") + [
        obj(LINK, 50, **{"output-port-id": 31, "input-port-id": 21})
    ]
    assert wanted_links(objects, "app:900:Firefox", "s") == [(32, 22)]


def test_a_window_finds_the_audio_of_a_child_process():
    choices = [("No audio", None), ("App: x", "app:30:x")]
    parents = {30: 20, 20: 10}
    assert window_audio(10, choices, lambda p: parents.get(p, 0)) == "app:30:x"
    assert window_audio(99, choices, lambda p: parents.get(p, 0)) is None


def test_only_sinks_of_gone_panels_are_stale():
    modules = [
        SimpleNamespace(index=i, argument=f"sink_name=jfshell_rec_{pid}")
        for i, pid in ((1, 100), (2, 200))
    ] + [SimpleNamespace(index=3, argument=None)]
    assert stale_modules(modules, lambda pid: pid == 200, 300) == [1]


def test_the_sink_is_made_linked_and_removed():
    done = []

    class Pulse:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def module_list(self):
            return []

        def module_load(self, name, args):
            done.append(name)
            return 77

        def module_unload(self, index):
            done.append(index)

    capture = AppCapture("app:900:Firefox", None, pulse=Pulse)

    def run(cmd, **_):
        if cmd[0] == "pw-link":
            done.append(tuple(cmd[1:]))
        return subprocess.CompletedProcess(cmd, 0, json.dumps(graph(capture.sink)), "")

    capture.run = run
    with capture as source:
        assert source == capture.sink + ".monitor"
    assert done[:3] == ["module-null-sink", ("31", "21"), ("32", "22")]
    assert done[-1] == 77
