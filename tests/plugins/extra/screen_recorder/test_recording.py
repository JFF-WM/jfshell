import struct
from datetime import datetime

import pytest

from src.plugins.extra.screen_recorder._recording import (
    DRM_MODIFIER_LINEAR,
    FOURCC_ARGB8888,
    FOURCC_XRGB8888,
    FRAME_FORMAT,
    HELPER_MAGIC,
    MSG_FRAME,
    MSG_SETUP,
    SETUP_FORMAT,
    RecorderError,
    build_settings,
    choose_format,
    find_encoder,
    gpu_codec,
    output_names,
    output_path,
    pack_frame,
    pack_setup,
    read_string,
    segment_path,
    string,
    u32,
)


def settings(**over):
    values = dict(
        encoder="/usr/bin/jff-desktop-encode",
        out_file="/tmp/a.mp4",
        fps=30,
        crf=23,
        cursor=False,
        linear=False,
        codec="",
    )
    values.update(over)
    return build_settings(**values)


def test_find_encoder_uses_the_helper_name():
    seen = []

    def which(name):
        seen.append(name)
        return "/usr/local/bin/jff-desktop-encode"

    assert find_encoder(which) == "/usr/local/bin/jff-desktop-encode"
    assert seen == ["jff-desktop-encode"]


def test_find_encoder_is_none_when_missing():
    assert find_encoder(lambda name: None) is None


def test_find_encoder_defaults_to_shutil_which(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/x/" + name)
    assert find_encoder() == "/x/jff-desktop-encode"


def test_output_path_is_named_after_the_start_time():
    path = output_path("/home/u/Videos", datetime(2026, 12, 3, 20, 39, 50))
    assert path == "/home/u/Videos/jfshell-recording-20261203_203950.mp4"


def test_segment_path_keeps_the_first_name_and_numbers_the_rest():
    assert segment_path("/tmp/a.mp4", 1) == "/tmp/a.mp4"
    assert segment_path("/tmp/a.mp4", 2) == "/tmp/a-2.mp4"
    assert segment_path("/tmp/a.b.mp4", 3) == "/tmp/a.b-3.mp4"


def test_gpu_codec_follows_the_picture_size():
    assert gpu_codec(None, (1920, 1080)) == "h264_vaapi"
    assert gpu_codec(None, (4096, 2160)) == "h264_vaapi"
    assert gpu_codec(None, (4480, 1080)) == "hevc_vaapi"


def test_gpu_codec_maps_software_names_and_keeps_vaapi_ones():
    assert gpu_codec("libx264", (1, 1)) == "h264_vaapi"
    assert gpu_codec("libx265", (1, 1)) == "hevc_vaapi"
    assert gpu_codec("av1_vaapi", (1, 1)) == "av1_vaapi"
    assert gpu_codec("libvpx", (1, 1)) is None


def test_choose_format_prefers_xrgb():
    formats = {FOURCC_ARGB8888: [1], FOURCC_XRGB8888: [2, 3]}
    assert choose_format(formats, False) == (FOURCC_XRGB8888, [2, 3])


def test_choose_format_falls_back_to_argb():
    assert choose_format({FOURCC_ARGB8888: [5]}, False) == (FOURCC_ARGB8888, [5])


def test_choose_format_without_a_usable_format_fails():
    with pytest.raises(RecorderError):
        choose_format({0x12345678: [0]}, False)


def test_choose_format_linear_keeps_only_the_linear_modifier():
    formats = {FOURCC_XRGB8888: [7, DRM_MODIFIER_LINEAR]}
    assert choose_format(formats, True) == (FOURCC_XRGB8888, [DRM_MODIFIER_LINEAR])


def test_choose_format_linear_fails_without_a_linear_modifier():
    with pytest.raises(RecorderError):
        choose_format({FOURCC_XRGB8888: [7]}, True)


def test_pack_setup_matches_the_helper_layout():
    message = pack_setup(
        (4480, 1080),
        FOURCC_XRGB8888,
        3,
        0x0123456789,
        [(0, 17920)],
        30,
        23,
        "hevc_vaapi",
        "/dev/dri/renderD128",
        "/tmp/a.mp4",
    )
    assert len(message) == struct.calcsize(SETUP_FORMAT)
    fields = struct.unpack(SETUP_FORMAT, message)
    assert fields[:9] == (
        MSG_SETUP,
        HELPER_MAGIC,
        4480,
        1080,
        FOURCC_XRGB8888,
        3,
        1,
        30,
        23,
    )
    assert fields[9] == 0x0123456789
    assert fields[10:14] == (0, 0, 0, 0)
    assert fields[14:18] == (17920, 0, 0, 0)
    assert fields[18].rstrip(b"\0") == b"hevc_vaapi"
    assert fields[19].rstrip(b"\0") == b"/dev/dri/renderD128"
    assert fields[20].rstrip(b"\0") == b"/tmp/a.mp4"


def test_pack_setup_carries_the_audio_source():
    args = ((1, 1), 0, 3, 0, [(0, 4)], 30, 23, "h264_vaapi", "/n", "/a")
    fields = struct.unpack(SETUP_FORMAT, pack_setup(*args, "alsa_output.x.monitor"))
    assert fields[21].rstrip(b"\0") == b"alsa_output.x.monitor"
    silent = struct.unpack(SETUP_FORMAT, pack_setup(*args))
    assert silent[21] == b"\0" * 256


def test_pack_setup_rejects_an_audio_source_that_does_not_fit():
    with pytest.raises(RecorderError):
        pack_setup(
            (1, 1), 0, 3, 0, [(0, 4)], 30, 23, "h264_vaapi", "/n", "/a", "a" * 256
        )


def test_pack_setup_rejects_a_path_that_does_not_fit():
    with pytest.raises(RecorderError):
        pack_setup(
            (1, 1), 0, 3, 0, [(0, 4)], 30, 23, "h264_vaapi", "/n", "/" + "a" * 1024
        )


def test_pack_setup_rejects_more_than_four_planes():
    with pytest.raises(RecorderError):
        pack_setup((1, 1), 0, 3, 0, [(0, 4)] * 5, 30, 23, "h264_vaapi", "/n", "/a")


def test_pack_frame_roundtrip():
    message = pack_frame(MSG_FRAME, 2, 1_500_000)
    assert struct.unpack(FRAME_FORMAT, message) == (MSG_FRAME, 2, 1_500_000)


def test_wire_string_roundtrip_and_padding():
    data = string("wl_shm")
    assert len(data) % 4 == 0
    assert read_string(data, 0) == ("wl_shm", len(data))


def test_u32_wraps_to_32_bits():
    assert u32(1, -1) == b"\x01\x00\x00\x00\xff\xff\xff\xff"


def test_build_settings_defaults_and_coercion():
    s = settings(fps="60", crf="26", cursor=1, linear=0, codec=" hevc_vaapi ")
    assert (s.fps, s.crf, s.cursor, s.linear, s.codec) == (
        60,
        26,
        True,
        False,
        "hevc_vaapi",
    )
    assert settings(codec="").codec is None


@pytest.mark.parametrize(
    "bad", [dict(fps=0), dict(fps="x"), dict(crf=-1), dict(crf=None)]
)
def test_build_settings_rejects_unusable_values(bad):
    with pytest.raises(RecorderError):
        settings(**bad)


def test_build_settings_output_is_none_for_every_monitor():
    assert settings().output is None
    assert settings(output="").output is None
    assert settings(output=None).output is None


def test_build_settings_keeps_the_chosen_output_name():
    assert settings(output=" DP-1 ").output == "DP-1"


def test_build_settings_audio_is_none_for_no_audio():
    assert settings().audio is None
    assert settings(audio="").audio is None
    assert settings(audio=None).audio is None


def test_build_settings_keeps_the_chosen_audio_source():
    assert settings(audio=" default ").audio == "default"


def test_output_names_sorted_unique_and_without_blanks():
    outputs = [
        {"name": "HDMI-A-1"},
        {"name": "DP-1"},
        {"name": "DP-1"},
        {"name": None},
        {},
    ]
    assert output_names(outputs) == ["DP-1", "HDMI-A-1"]


def test_output_names_of_nothing_is_empty():
    assert output_names(None) == []
    assert output_names([]) == []


def test_build_settings_window_is_none_for_no_window():
    assert settings().window is None
    assert settings(window="").window is None
    assert settings(window=None).window is None


def test_build_settings_keeps_the_chosen_window_id():
    assert settings(window=" 42 ").window == "42"
    assert settings(window=7).window == "7"
