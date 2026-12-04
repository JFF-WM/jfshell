import subprocess

import run


class _Pipe:
    def __init__(self, fail=None):
        self.lines = []
        self.fail = fail

    def write(self, text):
        if self.fail:
            raise self.fail
        self.lines.append(text)

    def flush(self):
        pass


class _Splash:
    def __init__(self, fail=None):
        self.stdin = _Pipe(fail)


def test_pip_detail_names_the_package_being_downloaded():
    line = "Collecting aiohttp (from -r requirements.txt (line 1))\n"
    assert run._pip_detail(line) == "Downloading aiohttp"


def test_pip_detail_names_the_wheel_being_built():
    line = "  Building wheel for pyamdgpuinfo (pyproject.toml) ... done\n"
    assert run._pip_detail(line) == "Building pyamdgpuinfo"


def test_pip_detail_reports_the_install_and_finish_stages():
    assert run._pip_detail("Installing collected packages: a, b\n") == (
        "Installing packages"
    )
    assert run._pip_detail("Successfully installed a-1 b-2\n") == "Finishing up"


def test_pip_detail_ignores_other_lines():
    assert run._pip_detail("Requirement already satisfied: numpy\n") == ""
    assert run._pip_detail("\n") == ""


def test_splash_send_writes_one_line_per_command():
    splash = _Splash()
    run._splash_send(splash, "step", "Step 3 of 4")
    run._splash_send(splash, "ready")
    run._splash_send(splash, "detail")
    assert splash.stdin.lines == ["step Step 3 of 4\n", "ready\n", "detail\n"]


def test_splash_send_keeps_the_text_on_a_single_line():
    splash = _Splash()
    run._splash_send(splash, "detail", "one\ntwo")
    assert splash.stdin.lines == ["detail one two\n"]


def test_splash_send_ignores_a_missing_or_closed_splash():
    run._splash_send(None, "step", "x")
    run._splash_send(_Splash(fail=BrokenPipeError()), "step", "x")
    run._splash_send(_Splash(fail=ValueError("closed")), "step", "x")


def test_start_splash_needs_a_wayland_session(tmp_path, monkeypatch):
    script = tmp_path / "src" / "core" / "splash.py"
    script.parent.mkdir(parents=True)
    script.write_text("")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert run._start_splash(tmp_path) is None


def test_start_splash_needs_the_splash_script(tmp_path, monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    assert run._start_splash(tmp_path) is None


def test_start_splash_launches_the_script_with_a_stdin_pipe(tmp_path, monkeypatch):
    script = tmp_path / "src" / "core" / "splash.py"
    script.parent.mkdir(parents=True)
    script.write_text("import sys\nsys.exit(0 if sys.stdin.read() == 'ok\\n' else 1)\n")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    proc = run._start_splash(tmp_path)
    assert isinstance(proc, subprocess.Popen)
    proc.stdin.write("ok\n")
    proc.stdin.close()
    assert proc.wait(timeout=10) == 0


def _fake_python(tmp_path, body):
    script = tmp_path / "python"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    return script


def test_pip_install_reports_progress_to_the_splash(tmp_path, capsys):
    python = _fake_python(
        tmp_path,
        "echo 'Collecting foo'\necho '  Building wheel for bar (x) ... done'\n"
        "echo 'Successfully installed foo-1'\n",
    )
    splash = _Splash()
    run._pip_install(python, tmp_path / "requirements.txt", splash)
    assert splash.stdin.lines == [
        "detail Downloading foo\n",
        "detail Building bar\n",
        "detail Finishing up\n",
    ]
    assert "Collecting foo" in capsys.readouterr().out


def test_pip_install_raises_when_pip_fails_with_a_splash(tmp_path):
    python = _fake_python(tmp_path, "echo boom\nexit 3\n")
    try:
        run._pip_install(python, tmp_path / "requirements.txt", _Splash())
    except subprocess.CalledProcessError as e:
        assert e.returncode == 3
    else:
        raise AssertionError("expected CalledProcessError")


def test_pip_install_without_a_splash_still_raises_on_failure(tmp_path):
    python = _fake_python(tmp_path, "exit 2\n")
    try:
        run._pip_install(python, tmp_path / "requirements.txt")
    except subprocess.CalledProcessError as e:
        assert e.returncode == 2
    else:
        raise AssertionError("expected CalledProcessError")
