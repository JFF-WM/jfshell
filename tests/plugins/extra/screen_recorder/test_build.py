import os
import shlex
import subprocess

import pytest

from src.plugins.extra.screen_recorder._build import (
    FFMPEG_LIBS,
    SOURCE_DIR,
    SOURCE_FILES,
    build_encoder,
    missing_requirements,
    output_tail,
    restart_command,
)
from src.plugins.extra.screen_recorder._recording import (
    RecorderError,
    data_home,
    find_helper,
    local_encoder_path,
)


def done(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def make_source(path):
    for name in SOURCE_FILES:
        (path / name).write_text("x")
    return str(path)


def test_the_source_and_the_makefile_ship_with_the_plugin():
    for name in SOURCE_FILES:
        assert os.path.isfile(os.path.join(SOURCE_DIR, name))


def test_data_home_follows_xdg_data_home(monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", "/data")
    assert data_home() == "/data/jfshell"
    assert local_encoder_path() == "/data/jfshell/bin/jff-desktop-encode"


def test_data_home_defaults_to_the_local_share_folder(monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", "/home/someone")
    assert data_home() == "/home/someone/.local/share/jfshell"


def test_find_helper_prefers_path(tmp_path):
    built = tmp_path / "bin" / "jff-desktop-encode"
    built.parent.mkdir()
    built.write_text("")
    built.chmod(0o755)
    assert find_helper(lambda name: "/usr/bin/" + name, str(tmp_path)) == (
        "/usr/bin/jff-desktop-encode"
    )


def test_find_helper_falls_back_to_the_built_one(tmp_path):
    built = tmp_path / "bin" / "jff-desktop-encode"
    built.parent.mkdir()
    built.write_text("")
    built.chmod(0o755)
    assert find_helper(lambda name: None, str(tmp_path)) == str(built)


def test_find_helper_ignores_a_file_that_is_not_executable(tmp_path):
    built = tmp_path / "bin" / "jff-desktop-encode"
    built.parent.mkdir()
    built.write_text("")
    built.chmod(0o644)
    assert find_helper(lambda name: None, str(tmp_path)) is None


def test_find_helper_is_none_when_it_is_nowhere(tmp_path):
    assert find_helper(lambda name: None, str(tmp_path)) is None


def test_find_helper_looks_up_the_helper_name_once(tmp_path):
    names = []
    find_helper(lambda name: names.append(name), str(tmp_path))
    assert names == ["jff-desktop-encode"]


def test_nothing_is_missing_when_the_tools_and_libraries_are_there(monkeypatch):
    monkeypatch.delenv("CC", raising=False)
    assert (
        missing_requirements(lambda name: "/usr/bin/" + name, lambda *a, **k: done())
        == []
    )


def test_missing_tools_are_named_and_pkg_config_is_not_asked_without_pkg_config(
    monkeypatch,
):
    monkeypatch.delenv("CC", raising=False)
    asked = []
    lookup = lambda name: None if name in ("make", "pkg-config") else "/usr/bin/" + name
    missing = missing_requirements(lookup, lambda *a, **k: asked.append(a) or done())
    assert missing == ["make (not found)", "pkg-config (not found)"]
    assert asked == []


def test_the_compiler_in_cc_is_the_one_looked_for(monkeypatch):
    monkeypatch.setenv("CC", "clang -m64")
    wanted = []
    missing_requirements(
        lambda name: wanted.append(name) or "/usr/bin/" + name,
        lambda *a, **k: done(),
    )
    assert wanted[0] == "clang"


def test_missing_ffmpeg_libraries_are_listed_by_name(monkeypatch):
    monkeypatch.delenv("CC", raising=False)

    def run(argv, **kwargs):
        return done(1 if argv[-1] in ("libavdevice", "libswresample") else 0)

    missing = missing_requirements(lambda name: "/usr/bin/" + name, run)
    assert missing == ["ffmpeg development files (libavdevice, libswresample)"]


def test_every_library_the_makefile_links_is_checked():
    makefile = open(os.path.join(SOURCE_DIR, "Makefile")).read()
    pkgs = next(l for l in makefile.splitlines() if l.startswith("PKGS"))
    assert set(pkgs.split("=")[1].split()) == set(FFMPEG_LIBS)


def test_output_tail_keeps_the_last_non_empty_lines():
    text = "\n".join(f"line {n}\n" for n in range(30))
    assert output_tail(text, 3) == "line 27\nline 28\nline 29"


def test_build_copies_the_source_runs_make_and_returns_the_helper(tmp_path):
    (tmp_path / "source").mkdir()
    source = make_source(tmp_path / "source")
    prefix = str(tmp_path / "prefix")
    work = str(tmp_path / "work")
    seen = {}

    def run(argv, **kwargs):
        seen["argv"] = argv
        seen["copied"] = sorted(os.listdir(work))
        helper = local_encoder_path(prefix)
        os.makedirs(os.path.dirname(helper))
        open(helper, "w").close()
        os.chmod(helper, 0o755)
        return done()

    path = build_encoder(prefix, work, source, run)
    assert path == local_encoder_path(prefix)
    assert seen["argv"] == ["make", "-C", work, "install", f"PREFIX={prefix}"]
    assert seen["copied"] == sorted(SOURCE_FILES)
    assert not os.path.exists(work)


def test_build_failure_carries_the_end_of_the_output(tmp_path):
    (tmp_path / "source").mkdir()
    source = make_source(tmp_path / "source")
    run = lambda argv, **kw: done(2, "", "cc: error: libavdevice/avdevice.h missing")
    with pytest.raises(RecorderError, match="(?s)the build failed.*avdevice.h missing"):
        build_encoder(str(tmp_path / "p"), str(tmp_path / "w"), source, run)


def test_build_fails_when_make_leaves_no_program(tmp_path):
    (tmp_path / "source").mkdir()
    source = make_source(tmp_path / "source")
    with pytest.raises(RecorderError, match="is not at"):
        build_encoder(
            str(tmp_path / "p"), str(tmp_path / "w"), source, lambda *a, **k: done()
        )


def test_build_fails_when_the_source_is_missing(tmp_path):
    with pytest.raises(RecorderError, match="no desktop-encode.c"):
        build_encoder(str(tmp_path / "p"), str(tmp_path / "w"), str(tmp_path))


def test_build_reports_a_make_that_cannot_run(tmp_path):
    (tmp_path / "source").mkdir()
    source = make_source(tmp_path / "source")

    def run(*a, **k):
        raise FileNotFoundError("make")

    with pytest.raises(RecorderError, match="could not run"):
        build_encoder(str(tmp_path / "p"), str(tmp_path / "w"), source, run)


def test_restart_command_runs_run_py_detached():
    argv = shlex.split(restart_command("/opt/jf shell", False))
    assert argv[:2] == ["bash", "-c"]
    assert "nohup python '/opt/jf shell/run.py'" in argv[2]
    assert argv[2].endswith("& disown")


def test_restart_command_goes_through_the_host_in_a_flatpak():
    argv = shlex.split(restart_command("/app/jfshell", True))
    assert argv[:4] == ["flatpak-spawn", "--host", "bash", "-c"]
