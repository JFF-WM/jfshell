import abc
import shutil
import os

from ._parse import (
    Update,
    parse_apk,
    parse_apt,
    parse_dnf,
    parse_flatpak,
    parse_pacman,
    parse_xbps,
    parse_zypper,
)


async def _run(asyncio_lib, subprocess_lib, timeout, *args) -> tuple[int | None, str]:
    """Runs a listing command: ``(exit code, stdout)``; ``(None, "")`` on failure."""
    try:
        proc = await asyncio_lib.create_subprocess_exec(
            *args,
            stdout=subprocess_lib.PIPE,
            stderr=subprocess_lib.DEVNULL,
        )
    except Exception:
        return None, ""
    try:
        stdout, _ = await asyncio_lib.wait_for(proc.communicate(), timeout=timeout)
    except Exception:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        return None, ""
    return proc.returncode, stdout.decode(errors="replace") if stdout else ""


class UpdateProvider(abc.ABC):
    def __init__(self, custom_command: str | None = None):
        self._custom_command = custom_command

    @property
    @abc.abstractmethod
    def name(self) -> str:
        pass

    @abc.abstractmethod
    def is_available(self) -> bool:
        pass

    @abc.abstractmethod
    def get_default_command(self) -> str:
        pass

    def get_update_command(self) -> str:
        return (
            self._custom_command if self._custom_command else self.get_default_command()
        )

    @abc.abstractmethod
    async def get_updates(
        self, asyncio_lib, subprocess_lib, timeout: int
    ) -> list[Update] | None:
        """The pending updates, or None when they could not be checked."""

    async def get_download_size(
        self, asyncio_lib, subprocess_lib, timeout: int
    ) -> int | None:
        """Bytes the pending updates have to download, None when unknown."""
        return None

    # Log with the past updates, for the package managers whose log can be read.
    history_log: str = ""


class PacmanProvider(UpdateProvider):
    @property
    def name(self):
        return "Pacman"

    history_log = "/var/log/pacman.log"

    def is_available(self):
        if not shutil.which("pacman"):
            return False
        try:
            if os.path.exists("/etc/os-release"):
                with open("/etc/os-release", "r") as f:
                    content = f.read().lower()
                    if "id=fedora" in content or "id_like=fedora" in content:
                        return False
        except Exception:
            pass
        return True

    def get_default_command(self):
        return "sudo pacman -Syu"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        # checkupdates (pacman-contrib) syncs a temporary database; without it
        # pacman -Qu still lists what the last -Sy saw.
        # Nothing to update is exit code 2 for the first and 1 for the second.
        if shutil.which("checkupdates"):
            args, good = ("checkupdates",), (0, 2)
        else:
            args, good = ("pacman", "-Qu"), (0, 1)
        code, out = await _run(asyncio_lib, subprocess_lib, timeout, *args)
        return parse_pacman(out) if code in good else None

    async def get_download_size(self, asyncio_lib, subprocess_lib, timeout):
        args = ["pacman", "-Sup", "--noconfirm", "--print-format", "%s"]
        # The database that checkupdates has just synced.
        database = os.path.join(
            os.environ.get("TMPDIR") or "/tmp", f"checkup-db-{os.getuid()}"
        )
        if shutil.which("checkupdates") and os.path.isdir(database):
            args += ["--dbpath", database]
        code, out = await _run(asyncio_lib, subprocess_lib, timeout, *args)
        if code != 0:
            return None
        return sum(int(line) for line in out.split() if line.isdigit())


class DnfProvider(UpdateProvider):
    @property
    def name(self):
        return "DNF"

    def is_available(self):
        return bool(shutil.which("dnf"))

    def get_default_command(self):
        return "sudo dnf upgrade"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        code, out = await _run(
            asyncio_lib, subprocess_lib, timeout, "dnf", "check-update", "-q"
        )
        # 100 means updates are available, 0 none, anything else an error.
        return parse_dnf(out) if code in (0, 100) else None


class AptProvider(UpdateProvider):
    @property
    def name(self):
        return "APT"

    def is_available(self):
        return bool(shutil.which("apt"))

    def get_default_command(self):
        return "sudo apt update && sudo apt upgrade -y"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        code, out = await _run(
            asyncio_lib, subprocess_lib, timeout, "apt-get", "-s", "upgrade"
        )
        return parse_apt(out) if code == 0 else None


class ZypperProvider(UpdateProvider):
    @property
    def name(self):
        return "Zypper"

    def is_available(self):
        return bool(shutil.which("zypper"))

    def get_default_command(self):
        return "sudo zypper update"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        code, out = await _run(asyncio_lib, subprocess_lib, timeout, "zypper", "-q", "lu")
        return parse_zypper(out) if code == 0 else None


class XbpsProvider(UpdateProvider):
    @property
    def name(self):
        return "XBPS"

    def is_available(self):
        return bool(shutil.which("xbps-install"))

    def get_default_command(self):
        return "sudo xbps-install -Su"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        code, out = await _run(asyncio_lib, subprocess_lib, timeout, "xbps-install", "-un")
        return parse_xbps(out) if code == 0 else None


class ApkProvider(UpdateProvider):
    @property
    def name(self):
        return "APK"

    def is_available(self):
        return bool(shutil.which("apk"))

    def get_default_command(self):
        return "sudo apk update && sudo apk upgrade"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        code, out = await _run(
            asyncio_lib, subprocess_lib, timeout, "apk", "version", "-l", "<"
        )
        return parse_apk(out) if code == 0 else None


class FlatpakProvider(UpdateProvider):
    @property
    def name(self):
        return "Flatpak"

    def is_available(self):
        return bool(shutil.which("flatpak"))

    def get_default_command(self):
        return "flatpak update -y"

    async def get_updates(self, asyncio_lib, subprocess_lib, timeout):
        code, out = await _run(
            asyncio_lib,
            subprocess_lib,
            timeout,
            "flatpak",
            "remote-ls",
            "--updates",
            "--columns=name,application,version,origin",
        )
        return parse_flatpak(out) if code == 0 else None
