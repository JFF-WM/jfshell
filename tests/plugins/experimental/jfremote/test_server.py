"""Tests: finding, starting and stopping jfremote (_server.py)."""

import json
import os
import sys
import time

import pytest

from src.plugins.experimental.jfremote._server import (
    START_SECONDS,
    Server,
    Service,
    child_env,
    find_command,
    read_admin_info,
    read_service,
)


def program(path, text="#!/bin/sh\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


@pytest.fixture
def home(tmp_path):
    (tmp_path / "bin").mkdir()
    program(tmp_path / "bin" / "python3")
    return tmp_path


def find(setting, home):
    return find_command(setting, home, str(home / "bin"))


def test_a_clone_is_run_with_python(home):
    script = program(home / "Git/jfremote/jfremote.py")
    assert find("", home) == [str(home / "bin/python3"), str(script)]


def test_the_virtualenv_next_to_the_script_wins(home):
    script = program(home / "x/jfremote.py")
    python = program(home / "x/.venv/bin/python")
    assert find(str(home / "x"), home) == [str(python), str(script)]
    assert find(str(script), home) == [str(python), str(script)]


def test_an_installed_one_comes_before_a_clone(home):
    program(home / "Git/jfremote/jfremote.py")
    installed = program(home / ".local/bin/jfremote")
    assert find("", home) == [str(installed)]


def test_a_command_line(home):
    assert find("python3 -m remote", home) == [str(home / "bin/python3"), "-m", "remote"]


def test_nothing_to_run(home):
    for setting in ("/nope", "nope --x", "'open quote", str(home / "bin")):
        assert find(setting, home) is None


def test_the_panels_own_python_is_not_passed_on():
    env = child_env(
        {
            "PATH": "/venv/bin:/usr/bin",
            "JFSHELL_VENV": "/venv/bin/python",
            "LD_PRELOAD": "x.so",
            "PYTHONPATH": "/panel",
            "WAYLAND_DISPLAY": "wayland-1",
        }
    )
    assert env == {"PATH": "/usr/bin", "WAYLAND_DISPLAY": "wayland-1"}


def test_an_old_admin_json_is_not_a_running_server(tmp_path):
    assert read_admin_info(tmp_path) is None
    file = tmp_path / "admin.json"
    file.write_text(json.dumps({"pid": 2**22 + 5, "url": "http://127.0.0.1:1/"}))
    assert read_admin_info(tmp_path) is None
    file.write_text(json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:1/"}))
    assert read_admin_info(tmp_path)["pid"] == os.getpid()


def wait(check):
    for _ in range(100):
        if check():
            return True
        time.sleep(0.05)
    return False


def test_start_fails_with_the_programs_last_words(tmp_path):
    server = Server(tmp_path, str(tmp_path / "log"))
    assert server.start([sys.executable, "-c", "raise SystemExit('no evdev')"]) is None
    assert wait(server.ended)
    assert server.last_words() == "no evdev"
    assert server.start(["/nope/nothing"])


def test_stop_only_ends_jfremote(tmp_path):
    server = Server(tmp_path, str(tmp_path / "log"))
    (tmp_path / "admin.json").write_text(
        json.dumps({"pid": os.getppid(), "url": "http://127.0.0.1:1/"})
    )
    server._is_jfremote = lambda pid: False
    assert server.stop() is False

    (tmp_path / "admin.json").unlink()
    server = Server(tmp_path, str(tmp_path / "log"))
    server.start([sys.executable, "-c", "import time; time.sleep(60)", "jfremote"])
    assert wait(lambda: server._is_jfremote(server._process.pid))
    assert server.running() and server.stop()
    assert wait(server.ended)


def test_the_service_is_what_systemd_says(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    states = "LoadState=loaded\\nActiveState=failed\\nUnitFileState=enabled\\n"
    program(tmp_path / "systemctl", f"#!/bin/sh\nprintf '{states}'\n")
    program(tmp_path / "journalctl", "#!/bin/sh\necho 'port taken'\n")
    assert read_service() == Service("failed", True, "port taken")
    program(tmp_path / "systemctl", "#!/bin/sh\necho LoadState=not-found\n")
    assert read_service() is None
    monkeypatch.setenv("PATH", "/nope")
    assert read_service() is None


def test_a_restart_from_outside_counts_as_starting():
    assert Service("activating", True).is_starting(False, 0)
    assert Service("active", True).is_starting(False, 1)
    assert not Service("active", True).is_starting(False, START_SECONDS)
    for state in ("inactive", "failed", "deactivating"):
        assert not Service(state, True).is_starting(False, 0)
        assert Service(state, True).is_starting(True, 0)
