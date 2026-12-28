"""Finds, starts and stops the jfremote program."""

import json
import os
import shlex
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

# What `jfremote.py service on` makes
UNIT = "jfremote.service"
# How long jfremote may take to answer after it was started
START_SECONDS = 20

# Folders a clone of jfremote is looked for in, under the home folder
CLONES = ("Git/jfremote", "git/jfremote", "src/jfremote", "Projects/jfremote", "jfremote")
# Set by run.py for the panel's own process
_PANEL_ONLY = ("LD_PRELOAD", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "JFSHELL_VENV")


@dataclass(frozen=True)
class Service:
    """jfremote as systemd sees it."""

    # systemd's ActiveState: active, activating, inactive, failed...
    state: str
    # Starts with every login
    enabled: bool
    # Its last line, once it failed
    said: str = ""

    @property
    def on(self) -> bool:
        return self.state not in ("inactive", "failed")

    def is_starting(self, asked: bool, silent: int) -> bool:
        """On its way up, while its admin page does not answer.

        Args:
            asked: It was turned on here a moment ago.
            silent: Looks in a row that found it active without an answer.
        """
        if self.state == "active":
            return silent < START_SECONDS
        if self.state in ("inactive", "failed", "deactivating"):
            return asked
        return True


def read_admin_info(state_dir: Path) -> Optional[Dict[str, Any]]:
    """``{"pid", "url"}`` of the running jfremote, None when it isn't running."""
    try:
        info = json.loads((Path(state_dir) / "admin.json").read_text("utf-8"))
        found = {"pid": int(info["pid"]), "url": str(info["url"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return found if _is_alive(found["pid"]) else None


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def child_env(environ: Mapping[str, str]) -> Dict[str, str]:
    """The environment without what only the panel's Python should get."""
    env = {k: v for k, v in environ.items() if k not in _PANEL_ONLY}
    venv = environ.get("JFSHELL_VENV")
    own = {str(Path(venv).parent)} if venv else set()
    if environ.get("VIRTUAL_ENV"):
        own.add(str(Path(environ["VIRTUAL_ENV"]) / "bin"))
    path = environ.get("PATH", os.defpath).split(os.pathsep)
    env["PATH"] = os.pathsep.join(p for p in path if p not in own)
    return env


def _run_file(script: Path, path: str) -> List[str]:
    for venv in (".venv", "venv"):
        python = script.parent / venv / "bin" / "python"
        if os.access(python, os.X_OK):
            return [str(python), str(script)]
    return [shutil.which("python3", path=path) or "python3", str(script)]


def find_command(setting: str, home: Path, path: str) -> Optional[List[str]]:
    """How to start jfremote.

    Args:
        setting: The user's own: jfremote.py, its folder, or a command line.
        home: Where installs and clones are looked for when it is empty.
        path: ``PATH`` to search.

    Returns:
        The command, or None when there is nothing to run.
    """
    setting = setting.strip()
    if setting:
        given = Path(setting).expanduser()
        if given.is_dir():
            given = given / "jfremote.py"
        if given.is_file():
            if given.suffix == ".py":
                return _run_file(given, path)
            return [str(given)] if os.access(given, os.X_OK) else None
        try:
            words = shlex.split(setting)
        except ValueError:
            return None
        if not words:
            return None
        words = [os.path.expanduser(word) for word in words]
        program = shutil.which(words[0], path=path)
        return [program, *words[1:]] if program else None

    installed = shutil.which("jfremote", path=path) or next(
        (
            str(p)
            for p in (home / ".local/bin/jfremote", Path("/usr/local/bin/jfremote"))
            if os.access(p, os.X_OK)
        ),
        None,
    )
    if installed:
        return [installed]
    for folder in CLONES:
        script = home / folder / "jfremote.py"
        if script.is_file():
            return _run_file(script, path)
    return None


def systemctl(*words: str) -> Tuple[bool, str]:
    """``(done, what it said)`` of the user's systemd. Blocking."""
    try:
        done = subprocess.run(
            ["systemctl", "--user", *words],
            env=child_env(os.environ),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    return done.returncode == 0, (done.stdout or done.stderr).strip()


def read_service() -> Optional[Service]:
    """jfremote's service, None when ``jfremote.py service on`` was never run."""
    ok, words = systemctl(
        "show", UNIT, "-p", "LoadState", "-p", "ActiveState", "-p", "UnitFileState"
    )
    found = dict(line.split("=", 1) for line in words.splitlines() if "=" in line)
    if not ok or found.get("LoadState") != "loaded":
        return None
    state = found.get("ActiveState", "")
    return Service(
        state,
        found.get("UnitFileState", "") == "enabled",
        _service_last_words() if state == "failed" else "",
    )


def _service_last_words() -> str:
    """The last line the service printed."""
    try:
        done = subprocess.run(
            ["journalctl", "--user", "-u", UNIT, "_TRANSPORT=stdout"]
            + ["-n", "1", "-o", "cat", "-q"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip()[:300]


class Server:
    """The jfremote process, whoever started it."""

    def __init__(self, state_dir: Path, log_path: str):
        self.state_dir = Path(state_dir)
        self.log_path = log_path
        self._process: Optional[subprocess.Popen] = None

    def start(self, command: List[str]) -> Optional[str]:
        """Starts it on its own, so that it outlives the panel. Returns an error."""
        env = child_env(os.environ)
        env["JFREMOTE_STATE_DIR"] = str(self.state_dir)
        env["PYTHONUNBUFFERED"] = "1"
        try:
            with open(self.log_path, "wb") as log:
                self._process = subprocess.Popen(
                    command,
                    env=env,
                    cwd=str(Path.home()),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except OSError as error:
            return str(error)
        return None

    def ended(self) -> bool:
        """True once the process started here is gone. Also reaps it: a dead
        child that nobody waited for still looks alive in ``admin.json``."""
        return self._process is not None and self._process.poll() is not None

    def running(self) -> bool:
        """Is the process started here still there?"""
        return self._process is not None and self._process.poll() is None

    def last_words(self) -> str:
        """The last line it printed."""
        try:
            with open(self.log_path, encoding="utf-8", errors="replace") as log:
                lines = [line.strip() for line in log if line.strip()]
        except OSError:
            return ""
        return lines[-1][:300] if lines else ""

    def stop(self) -> bool:
        """Asks jfremote to stop; it puts the desktop back on its way out."""
        info = read_admin_info(self.state_dir)
        pid = info["pid"] if info else None
        if pid is None and self.running():
            pid = self._process.pid
        if pid is None or not self._is_jfremote(pid):
            return False
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return False
        return True

    @staticmethod
    def _is_jfremote(pid: int) -> bool:
        """admin.json can be old and its number belong to another program now."""
        try:
            return b"jfremote" in Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False
