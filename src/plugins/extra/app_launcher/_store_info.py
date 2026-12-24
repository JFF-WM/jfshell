"""What Flathub says about an app, in words for the install window."""

import re
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, List, Mapping, NamedTuple, Optional, Tuple

from src.shared.i18n import tr, trn



FOLDERS = {
    "xdg-desktop": tr("Desktop", ctx="folder"),
    "xdg-documents": tr("Documents", ctx="folder"),
    "xdg-download": tr("Downloads", ctx="folder"),
    "xdg-music": tr("Music", ctx="folder"),
    "xdg-pictures": tr("Pictures", ctx="folder"),
    "xdg-public-share": tr("Public", ctx="folder"),
    "xdg-videos": tr("Videos", ctx="folder"),
}
ALL_FILES = ("host", "home", "~")


class Access(NamedTuple):
    """One thing an app may do; ``sensitive`` ones deserve a second look."""

    icon: str
    text: str
    sensitive: bool = False


def _names(value: Any) -> List[str]:
    return [str(item) for item in value] if isinstance(value, (list, tuple)) else []


def _files(filesystems: List[str]) -> Tuple[Optional[Access], bool]:
    """The access to files, and whether it is to all of them."""
    everything, folders, changes = False, [], False
    for entry in filesystems:
        path, _, mode = entry.partition(":")
        if path.startswith("!"):
            continue
        if path in ALL_FILES:
            everything = True
            changes = changes or mode != "ro"
            continue
        name = FOLDERS.get(path.split("/")[0])
        if name and name not in folders:
            folders.append(name)
            changes = changes or mode != "ro"
    verb = tr("Read and change") if changes else tr("Read")
    if everything:
        return Access("folder", tr("{verb} all your files", verb=verb), True), True
    if folders:
        return Access("folder", f"{verb} {', '.join(sorted(folders))}"), False
    return None, False


def accesses(permissions: Optional[Mapping[str, Any]]) -> List[Access]:
    """What the sandbox of an app lets it do, the sensitive things first.

    None, for an app whose permissions are not known, gives an empty list.
    """
    if permissions is None:
        return []
    shared = _names(permissions.get("shared"))
    sockets = _names(permissions.get("sockets"))
    devices = _names(permissions.get("devices"))
    session = permissions.get("session-bus")
    talk = _names(session.get("talk")) if isinstance(session, Mapping) else []
    files, all_files = _files(_names(permissions.get("filesystems")))

    found = []
    if "org.freedesktop.Flatpak" in talk:
        found.append(Access("terminal-2", tr("Run commands outside its sandbox"), True))
    if files:
        found.append(files)
    if "all" in devices:
        found.append(
            Access("camera", tr("Use the camera and every other device"), True)
        )
    if "org.freedesktop.secrets" in talk:
        found.append(Access("key", tr("Use the keyring with your passwords"), True))
    if "session-bus" in sockets or "system-bus" in sockets:
        found.append(Access("puzzle", tr("Control other apps and services"), True))
    if "ssh-auth" in sockets:
        found.append(Access("key", tr("Use your SSH keys"), True))
    if "x11" in sockets and "fallback-x11" not in sockets:
        found.append(
            Access("app-window", tr("See the windows of other X11 apps"), True)
        )
    if "network" in shared:
        found.append(Access("world", tr("Use the internet")))
    if "pulseaudio" in sockets:
        found.append(Access("microphone", tr("Play sound and use the microphone")))
    if "cups" in sockets:
        found.append(Access("printer", tr("Print")))
    if not all_files:
        found.append(
            Access(
                "lock", tr("Not your other files") if files else tr("Not your files")
            )
        )
    return sorted(found, key=lambda access: not access.sensitive)


class _Blocks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks: List[str] = []
        self._text = ""
        self._bullet = ""

    def _end(self):
        text = " ".join(self._text.split())
        if text:
            self.blocks.append(self._bullet + text)
        self._text = self._bullet = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("p", "ul", "ol", "li"):
            self._end()
        if tag == "li":
            self._bullet = "•  "

    def handle_endtag(self, tag):
        if tag in ("p", "ul", "ol", "li"):
            self._end()

    def handle_data(self, data):
        self._text += data

    def close(self):
        super().close()
        self._end()


def paragraphs(description: Any) -> List[str]:
    """The paragraphs and list items of a description in HTML."""
    parser = _Blocks()
    parser.feed(str(description or ""))
    parser.close()
    return parser.blocks


def size_words(size: Any) -> str:
    """``133 MB``, empty when not known."""
    if not isinstance(size, (int, float)) or size <= 0:
        return ""
    for unit, value in (("GB", 1e9), ("MB", 1e6)):
        if size >= value:
            number = size / value
            return f"{number:.1f} {unit}" if number < 10 else f"{number:.0f} {unit}"
    return f"{max(size / 1e3, 1):.0f} kB"


def count_words(count: Any) -> str:
    """``4.2 M``, empty when not known."""
    if not isinstance(count, (int, float)) or count <= 0:
        return ""
    for unit, value in (("M", 1e6), ("k", 1e3)):
        if count >= value:
            number = count / value
            return f"{number:.1f} {unit}" if number < 10 else f"{number:.0f} {unit}"
    return str(int(count))


def age_words(timestamp: Any, now: datetime) -> str:
    """``3 days ago``, empty when not known."""
    try:
        days = (now.date() - datetime.fromtimestamp(int(timestamp)).date()).days
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if days <= 0:
        return tr("Today")
    if days >= 365:
        return trn("{n} year ago", "{n} years ago", days // 365)
    if days >= 30:
        return trn("{n} month ago", "{n} months ago", days // 30)
    return trn("{n} day ago", "{n} days ago", days)


def licence_words(licence: Any) -> str:
    text = str(licence or "")
    return tr("Proprietary") if text.startswith("LicenseRef-proprietary") else text


def is_verified(data: Mapping[str, Any]) -> bool:
    metadata = data.get("metadata") or {}
    return str(metadata.get("flathub::verification::verified")).lower() == "true"


class Shot(NamedTuple):
    small: str
    large: str


def screenshots(data: Mapping[str, Any], limit: int = 8) -> List[Shot]:
    """The pictures of an app, each as a thumbnail and one for the page."""
    found = []
    for shot in data.get("screenshots") or []:
        sizes = [
            (int(size.get("width") or 0), size["src"])
            for size in shot.get("sizes") or []
            if size.get("src")
        ]
        if not sizes:
            continue
        sizes.sort()

        def at_least(width, sizes=sizes):
            return next((src for w, src in sizes if w >= width), sizes[-1][1])

        found.append(Shot(at_least(200), at_least(1200)))
    return found[:limit]


_COLOURS = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
_STEP = re.compile(r"(\d+)/(\d+)…")
_PERCENT = re.compile(r"(\d{1,3})%")


class Progress:
    """Reads what ``flatpak install`` writes to a terminal."""

    def __init__(self):
        self.fraction: Optional[float] = None  # None until a download starts
        self.error = ""
        self._rest = ""

    def feed(self, text: str) -> None:
        *lines, self._rest = re.split(r"[\r\n]", self._rest + text)
        for line in (*lines, self._rest):
            self._read(_COLOURS.sub("", line).strip())

    def _read(self, line: str) -> None:
        percent = _PERCENT.search(line)
        if percent and "…" in line:
            step = _STEP.search(line)
            number, total = map(int, step.groups()) if step else (1, 1)
            done = (number - 1 + int(percent[1]) / 100) / max(total, 1)
            self.fraction = min(max(self.fraction or 0.0, done), 1.0)
        elif line.startswith("error: "):
            self.error = line[len("error: ") :]
