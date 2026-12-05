import os
import subprocess

from src.plugins.extra.screen_recorder._build import (
    SOURCE_FILES,
    build_encoder,
    current_helper,
    usable_helper,
)
from src.plugins.extra.screen_recorder._recording import local_encoder_path


def project(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for name in SOURCE_FILES:
        (source / name).write_text(name)
    return str(source), str(tmp_path / "prefix"), str(tmp_path / "work")


def make(prefix):
    def run(cmd, **_):
        built = local_encoder_path(prefix)
        os.makedirs(os.path.dirname(built), exist_ok=True)
        with open(built, "w") as f:
            f.write("binary")
        os.chmod(built, 0o755)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return run


def test_a_fresh_build_is_current(tmp_path):
    source, prefix, work = project(tmp_path)
    assert current_helper(prefix, source) is None
    built = build_encoder(prefix, work, source, make(prefix))
    assert current_helper(prefix, source) == built


def test_changed_source_asks_for_a_new_build(tmp_path):
    source, prefix, work = project(tmp_path)
    build_encoder(prefix, work, source, make(prefix))
    with open(os.path.join(source, "desktop-encode.c"), "a") as f:
        f.write("changed")
    assert current_helper(prefix, source) is None


def test_a_binary_without_a_stamp_is_built_again(tmp_path):
    source, prefix, _ = project(tmp_path)
    make(prefix)([])
    assert current_helper(prefix, source) is None


def test_the_current_build_wins_over_one_in_path(tmp_path):
    source, prefix, work = project(tmp_path)
    in_path = lambda name: "/usr/bin/" + name
    assert usable_helper(prefix, source, in_path) == "/usr/bin/jff-desktop-encode"
    built = build_encoder(prefix, work, source, make(prefix))
    assert usable_helper(prefix, source, in_path) == built
