"""Build the GPU encoder helper from the source that comes with the plugin.

The source (``desktop-encode.c`` and its ``Makefile``) is copied to a folder in the
cache and built there, so a read-only install of jfshell is fine. The program is
installed into the user's jfshell data folder, never system-wide, where
``find_helper`` looks for it after PATH. ``_session`` does not know any of this.
"""

import hashlib
import os
import shlex
import shutil
import subprocess
from typing import Callable, List, Optional



from src.shared.i18n import tr

from ._recording import (
    HELPER_NAME,
    RecorderError,
    data_home,
    find_helper,
    local_encoder_path,
)

SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE_FILES = ("desktop-encode.c", "Makefile")
FFMPEG_LIBS = (
    "libavcodec",
    "libavdevice",
    "libavfilter",
    "libavformat",
    "libavutil",
    "libswresample",
)
BUILD_TIMEOUT = 300
TAIL_LINES = 12
INSTALL_HINT = (
    "Arch: pacman -S base-devel ffmpeg. "
    "Debian, Ubuntu: apt install build-essential pkg-config libavcodec-dev "
    "libavdevice-dev libavfilter-dev libavformat-dev libavutil-dev libswresample-dev."
)


def build_dir() -> str:
    """The folder the source is built in: ``$XDG_CACHE_HOME/jfshell/screen-recorder-build``."""
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return os.path.join(os.path.expanduser(base), "jfshell", "screen-recorder-build")


def source_digest(source_dir: str = SOURCE_DIR) -> Optional[str]:
    """SHA-256 over the helper's source files, None when one can't be read."""
    digest = hashlib.sha256()
    try:
        for name in SOURCE_FILES:
            with open(os.path.join(source_dir, name), "rb") as f:
                data = f.read()
            digest.update(f"{name} {len(data)}\n".encode() + data)
    except OSError:
        return None
    return digest.hexdigest()


def stamp_path(prefix: Optional[str] = None) -> str:
    """The file next to the built helper that says which source it came from."""
    return local_encoder_path(prefix) + ".sha256"


def current_helper(
    prefix: Optional[str] = None, source_dir: str = SOURCE_DIR
) -> Optional[str]:
    """The helper the plugin built, only when it matches the source it ships now.

    Args:
        prefix: Install prefix, the jfshell data folder when omitted.
        source_dir: Folder holding ``desktop-encode.c`` and the ``Makefile``.

    Returns:
        The path of the helper, None when it has to be built (again).
    """
    built = local_encoder_path(prefix)
    wanted = source_digest(source_dir)
    if wanted is None or not os.access(built, os.X_OK):
        return None
    try:
        with open(stamp_path(prefix), encoding="ascii") as f:
            found = f.read().strip()
    except (OSError, UnicodeError):
        return None
    return built if found == wanted else None


def usable_helper(
    prefix: Optional[str] = None,
    source_dir: str = SOURCE_DIR,
    which: Optional[Callable[[str], Optional[str]]] = None,
) -> Optional[str]:
    """The helper to record with: the up to date one, else any that can be found."""
    return current_helper(prefix, source_dir) or find_helper(which, prefix)


def missing_requirements(
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run,
) -> List[str]:
    """What the build needs and this machine lacks.

    Args:
        which: Lookup function, ``shutil.which`` when omitted.
        run: ``subprocess.run`` look-alike, used to ask pkg-config for the libraries.

    Returns:
        A line for each missing tool or library, empty when the build can go ahead.
    """
    lookup = which if which is not None else shutil.which
    compiler = (shlex.split(os.environ.get("CC", "")) or ["cc"])[0]
    missing = [
        tr("{tool} (not found)", tool=tool)
        for tool in (compiler, "make", "pkg-config")
        if lookup(tool) is None
    ]
    if lookup("pkg-config") is None:
        return missing
    absent = []
    for lib in FFMPEG_LIBS:
        try:
            found = run(["pkg-config", "--exists", lib], capture_output=True, text=True)
        except OSError:
            found = None
        if found is None or found.returncode != 0:
            absent.append(lib)
    if absent:
        missing.append(tr("ffmpeg development files (") + ", ".join(absent) + ")")
    return missing


def output_tail(text: str, lines: int = TAIL_LINES) -> str:
    """The last non-empty lines of a build's output."""
    kept = [line for line in text.splitlines() if line.strip()]
    return "\n".join(kept[-lines:])


def build_encoder(
    prefix: Optional[str] = None,
    work_dir: Optional[str] = None,
    source_dir: str = SOURCE_DIR,
    run: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run,
) -> str:
    """Build the helper and install it under ``prefix/bin``.

    Args:
        prefix: Install prefix, the jfshell data folder when omitted.
        work_dir: Folder to build in, a folder in the cache when omitted.
        source_dir: Folder holding ``desktop-encode.c`` and the ``Makefile``.
        run: ``subprocess.run`` look-alike that runs ``make``.

    Returns:
        The path of the installed helper.

    Raises:
        RecorderError: The source is missing, ``make`` fails or the program is not there after it.
    """
    prefix = prefix if prefix is not None else data_home()
    work = work_dir if work_dir is not None else build_dir()
    for name in SOURCE_FILES:
        if not os.path.isfile(os.path.join(source_dir, name)):
            raise RecorderError(f"the plugin has no {name} to build")
    try:
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
        for name in SOURCE_FILES:
            shutil.copy(os.path.join(source_dir, name), os.path.join(work, name))
        result = run(
            ["make", "-C", work, "install", f"PREFIX={prefix}"],
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise RecorderError(f"the build could not run: {err}") from None
    if result.returncode != 0:
        tail = output_tail((result.stdout or "") + "\n" + (result.stderr or ""))
        raise RecorderError("the build failed:\n" + tail)
    built = local_encoder_path(prefix)
    if not os.access(built, os.X_OK):
        raise RecorderError(f"the build finished but {HELPER_NAME} is not at {built}")
    digest = source_digest(source_dir)
    try:
        with open(stamp_path(prefix), "w", encoding="ascii") as f:
            f.write(f"{digest}\n")
    except OSError as err:
        raise RecorderError(f"can't write {stamp_path(prefix)}: {err}") from None
    shutil.rmtree(work, ignore_errors=True)
    return built


def restart_command(root_path: str, in_flatpak: bool) -> str:
    """The shell command that starts the panel again through ``run.py``.

    The new launcher ends the running panel itself, so this does not stop anything.

    Args:
        root_path: Folder of ``run.py``.
        in_flatpak: Run inside a Flatpak sandbox, so go through the host.

    Returns:
        The command, ready for ``run_cmd``.
    """
    run_script = shlex.quote(os.path.join(root_path, "run.py"))
    detached = f"(nohup python {run_script} > /dev/null 2>&1 &) & disown"
    argv = ["bash", "-c", detached]
    if in_flatpak:
        argv = ["flatpak-spawn", "--host"] + argv
    return shlex.join(argv)
