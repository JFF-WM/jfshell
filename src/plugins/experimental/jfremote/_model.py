"""What jfremote reports, and the words the window uses for it. No GTK here."""

import fnmatch
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

MODE_LABELS = {
    "touchpad": "Touchpad",
    "airmouse": "Air Mouse",
    "game": "Gamepad",
    "view": "Screen View",
    "commands": "Commands",
    "settings": "Settings",
}

STREAM_LABELS = {
    "windows": "Sees the window list",
    "game": "Plays or watches a window",
    "audio": "Hears a window",
    "mirror": "Shows the phone's screen here",
}


@dataclass
class PairedDevice:
    device_id: str
    name: str
    permissions: str = "control"
    last_seen: float = 0.0
    last_ip: str = ""
    created: float = 0.0
    allowed_outputs: List[str] = field(default_factory=list)
    # May the phone use the menu (apps, Steam, commands, monitors)? Off until
    # the server says otherwise.
    menu: bool = False


@dataclass
class LiveSession:
    session_id: str
    device_id: str
    device_name: str
    kind: str
    ip: str
    detail: str
    started: float


@dataclass
class ScreenInfo:
    name: str
    width: Optional[int] = None
    height: Optional[int] = None
    enabled: bool = True
    transient: bool = False


@dataclass
class LiveClient:
    client_id: str
    name: str
    permissions: str
    mode: str
    transport: str
    client_ip: str
    mac: str
    model: str


def _items(reply: Any, key: str) -> List[Dict[str, Any]]:
    found = reply.get(key) if isinstance(reply, dict) else None
    return [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []


def parse_devices(reply: Any) -> List[PairedDevice]:
    return [
        PairedDevice(
            device_id=str(d.get("id", "")),
            name=str(d.get("name") or "Phone"),
            permissions=str(d.get("permissions") or "control"),
            last_seen=float(d.get("last_seen") or 0.0),
            last_ip=str(d.get("last_ip") or ""),
            created=float(d.get("created") or 0.0),
            allowed_outputs=[
                str(o) for o in (d.get("allowed_outputs") or []) if str(o).strip()
            ],
            menu=d.get("menu") is True,
        )
        for d in _items(reply, "devices")
    ]


def parse_sessions(reply: Any) -> List[LiveSession]:
    return [
        LiveSession(
            session_id=str(s.get("id", "")),
            device_id=str(s.get("device_id", "")),
            device_name=str(s.get("device_name") or "Phone"),
            kind=str(s.get("kind") or ""),
            ip=str(s.get("ip") or ""),
            detail=str(s.get("detail") or ""),
            started=float(s.get("started") or 0.0),
        )
        for s in _items(reply, "sessions")
    ]


def parse_screens(reply: Any, key: str) -> List[ScreenInfo]:
    return [
        ScreenInfo(
            name=str(m["name"]),
            width=m.get("width"),
            height=m.get("height"),
            enabled=bool(m.get("enabled", True)),
            transient=bool(
                m.get("transient", str(m["name"]).startswith("TRANSIENT"))
            ),
        )
        for m in _items(reply, key)
        if m.get("name")
    ]


def parse_scripts(reply: Any) -> List[Tuple[str, str]]:
    """``[(file name, label)]``."""
    return [
        (str(s["filename"]), str(s.get("label") or s["filename"]))
        for s in _items(reply, "scripts")
        if s.get("filename")
    ]


def parse_clients(raw: Any) -> List[LiveClient]:
    parsed = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        client_id = str(item.get("id") or item.get("device_id") or "")
        if not client_id:
            continue
        name = str(item.get("name") or item.get("model") or "Phone")
        parsed.append(
            LiveClient(
                client_id=client_id,
                name=name,
                permissions=str(item.get("permissions") or "control"),
                mode=str(item.get("mode") or "touchpad"),
                transport=str(item.get("transport") or "network"),
                client_ip=str(item.get("client_ip") or item.get("ip") or ""),
                mac=str(item.get("mac") or ""),
                model=str(item.get("model") or name),
            )
        )
    return parsed


@dataclass
class State:
    """All that the window shows."""

    online: bool = False
    # Why it is not online, in the words of jfremote or of the system
    error: str = ""
    starting: bool = False
    # False when there is no jfremote to start
    found: bool = True
    start_with_panel: bool = False
    paused: bool = False
    now: float = 0.0
    status: Dict[str, Any] = field(default_factory=dict)
    # False until the first list of phones came
    loaded: bool = False
    devices: List[PairedDevice] = field(default_factory=list)
    clients: List[LiveClient] = field(default_factory=list)
    sessions: List[LiveSession] = field(default_factory=list)
    monitors: List[ScreenInfo] = field(default_factory=list)
    outputs: List[ScreenInfo] = field(default_factory=list)
    # The same screens as the compositor lists them, with their place
    places: List[Dict[str, Any]] = field(default_factory=list)
    scripts: List[Tuple[str, str]] = field(default_factory=list)
    log: List[str] = field(default_factory=list)

    def client(self, device_id: Optional[str]) -> Optional[LiveClient]:
        return next((c for c in self.clients if c.client_id == device_id), None)

    def is_live(self, device_id: Optional[str]) -> bool:
        return self.client(device_id) is not None or any(
            s.device_id == device_id for s in self.sessions
        )

    def connected_since(self, device_id: str) -> float:
        started = [s.started for s in self.sessions if s.device_id == device_id]
        return min(started, default=0.0)


# Which screens a phone sees. A rule is a name or a pattern such as TRANSIENT*.


def sees(name: str, rules: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, rule) for rule in rules)


def with_screen(
    rules: Sequence[str], name: str, on: bool, shown: Sequence[str]
) -> List[str]:
    """The rules after one screen was switched on or off.

    Switching off a screen that a pattern lets through drops the pattern; the
    other ``shown`` screens it let through are then named one by one.
    """
    if on:
        return list(rules) if sees(name, rules) else [*rules, name]
    kept = [rule for rule in rules if not fnmatch.fnmatchcase(name, rule)]
    lost = [s for s in shown if s != name and sees(s, rules) and not sees(s, kept)]
    return kept + lost


def other_rules(rules: Sequence[str], shown: Sequence[str]) -> List[str]:
    """Rules that no drawn screen stands for."""
    return [rule for rule in rules if rule not in shown]


# Words


def mode_label(mode: str) -> str:
    return MODE_LABELS.get(mode, mode.replace("_", " ").capitalize())


def transport_label(transport: str) -> str:
    return "Bluetooth" if transport == "bluetooth" else "Wi-Fi"


def duration(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return "less than a minute"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    if seconds < 172800:
        return f"{round(seconds / 3600)} h"
    return f"{round(seconds / 86400)} days"


def seen_text(last_seen: float, now: float) -> str:
    if not last_seen:
        return "Never connected"
    if now - last_seen < 60:
        return "Seen just now"
    return f"Seen {duration(now - last_seen)} ago"


def day(when: float) -> str:
    """``3 December``, with the year when it is another one."""
    date = time.localtime(when)
    year = "" if date.tm_year == time.localtime().tm_year else f" {date.tm_year}"
    return f"{date.tm_mday} {time.strftime('%B', date)}{year}"


def countdown(seconds: float) -> str:
    left = max(0, round(seconds))
    return f"{left // 60}:{left % 60:02}"


def screens_text(names: Sequence[str]) -> str:
    return ", ".join(names) if names else "no screen"


def log_text(message: str) -> str:
    """One line of jfremote's log in plain words; one it doesn't know as it is."""
    for pattern, words in _LOG:
        found = pattern.match(message)
        if found:
            return words(*found.groups()) if callable(words) else words
    return message


_LOG = [
    (re.compile(pattern), words)
    for pattern, words in (
        (r"paired device=(.+?) id=", lambda n: f"{n} was paired"),
        (r"revoked device=(.+?) id=", lambda n: f"{n} was removed"),
        (
            r"access device=(.+?) id=\S+ now=(\w+)",
            lambda n, a: f"{n} may {'control' if a == 'control' else 'only watch'}",
        ),
        (
            r"outputs device=(.+?) id=\S+ allowed=(.+)",
            lambda n, o: (
                f"{n} may see "
                + screens_text([] if o == "none" else o.split(","))
            ),
        ),
        (
            r"menu device=(.+?) id=\S+ now=(\w+)",
            lambda n, s: f"{n} may {'' if s == 'on' else 'not '}use the menu",
        ),
        (r"renamed device=(.+) -> (.+) id=", lambda a, b: f"{a} is now {b}"),
        (r"watching device=(.+?) id=", lambda n: f"{n} looked at your windows"),
        (
            r"failed attempt ip=(\S+) .*?: (.+)",
            lambda ip, why: f"Turned away {ip}: {_lockout(why)}",
        ),
        (
            r"failed pairing ip=(\S+): (.+)",
            lambda ip, why: f"Pairing refused to {ip}: {_lockout(why)}",
        ),
        (
            r"refused device=(.+?) (?:ip|ws) ?.*: (.+)",
            lambda n, why: f"Refused {n.strip(chr(39))}: {why}",
        ),
        (
            r"admin kicked session=\S+ kind=(\S+) device=(.+)",
            lambda _, n: f"{n} was disconnected",
        ),
        (r"admin paused", "Access paused"),
        (r"admin resumed", "Access resumed"),
        (r"admin restored", "Desktop put back"),
        (r"admin opened a pairing", "Pairing started"),
        (r"admin cancelled the pairing", "Pairing cancelled"),
        (r"admin added private app pattern=(.+)", lambda p: f"{p} is now private"),
        (
            r"admin removed private app pattern=(.+)",
            lambda p: f"{p} is not private any more",
        ),
        (r"admin cleared lockouts", "Blocked addresses cleared"),
        (r"rotated the server certificate", "New certificate made"),
    )
]


def _lockout(why: str) -> str:
    return re.sub(r" -> locked out for \d+s", ", now blocked", why)


def activity(
    lines: Sequence[str], limit: int, today: Optional[str] = None
) -> List[Tuple[str, str]]:
    """``[(when, what)]``, the newest first.

    The panel signing in to jfremote is left out, equal lines in a row are
    counted.
    """
    today = today or time.strftime("%Y-%m-%d")
    found: List[List[Any]] = []
    for line in reversed(lines):
        parts = re.match(r"(\d{4}-(\d\d)-(\d\d)) (\d\d:\d\d):\d\d (.*)", line)
        if not parts:
            continue
        date, month, day, clock, message = parts.groups()
        if message == "admin page opened":
            continue
        what = log_text(message)
        if found and found[-1][1] == what:
            found[-1][2] += 1
            continue
        if len(found) == limit:
            break
        if date != today:
            month_name = time.strftime("%b", (2000, int(month), 1, 0, 0, 0, 0, 1, 0))
            clock = f"{int(day)} {month_name} {clock}"
        found.append([clock, what, 1])
    return [(when, f"{what} ({n} times)" if n > 1 else what) for when, what, n in found]


def qr_pixels(svg: str, target: int) -> Tuple[bytes, int]:
    """The server's QR code (segno's SVG) as RGBA pixels, and their side.

    Done by hand so that no SVG loader is needed; a module is a whole number
    of pixels, which keeps the code sharp.
    """
    light = re.search(r'fill="(#[0-9a-fA-F]{6})"\s+d="M0 0h(\d+)v(\d+)', svg)
    dark = re.search(r'stroke="(#[0-9a-fA-F]{6})"\s+d="([^"]+)"', svg)
    if not light or not dark:
        raise ValueError("unknown QR code picture")
    size = int(light.group(2))
    off = bytes.fromhex(light.group(1)[1:]) + b"\xff"
    on = bytes.fromhex(dark.group(1)[1:]) + b"\xff"

    grid = [[False] * size for _ in range(size)]
    x = y = 0.0
    for command, a, b in re.findall(
        r"([MmHh])\s*(-?[\d.]+)(?:[\s,]+(-?[\d.]+))?", dark.group(2)
    ):
        if command == "M":
            x, y = float(a), float(b)
        elif command == "m":
            x, y = x + float(a), y + float(b)
        else:
            run = int(float(a))
            for column in range(int(x), int(x) + run):
                grid[int(y)][column] = True
            x += run

    scale = max(1, target // size)
    pixels = bytearray()
    for row in grid:
        pixels += b"".join((on if cell else off) * scale for cell in row) * scale
    return bytes(pixels), size * scale
