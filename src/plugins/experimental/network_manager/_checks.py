"""Tests each stop between the PC and the internet, and says what is wrong.

The stops are the cable or the Wi-Fi, the router, the DNS server and the internet.
``diagnose`` is pure; the functions that send something are at the end.
"""

import asyncio
import os
import random
import re
import shutil
import socket
import struct
import time
from pathlib import Path
from typing import List, NamedTuple, Optional, Sequence

from src.shared.i18n import tr



OK, WARN, BAD, WAIT = "ok", "warn", "bad", "wait"
RETRY, CONNECT = "retry", "connect"
NET_DIR = "/sys/class/net"
SLOW_CABLE = 100  # Mb/s
WEAK_SIGNAL = 35  # percent
TIMEOUT = 1.5  # seconds, for each of two attempts
DNS_NAME = "example.com"
# Looked up the way every program does it; one that works is enough.
KNOWN_NAMES = ("example.com", "wikipedia.org", "cloudflare.com")
LOOKUP_TIMEOUT = 4  # seconds
_PING_TIME = re.compile(r"time[=<]([\d.]+)")


class Results(NamedTuple):
    """Milliseconds each stop took to answer, None without an answer."""

    router: Optional[float]
    dns: Optional[float]
    internet: Optional[float]


class Cable(NamedTuple):
    device: str
    plugged: Optional[bool]  # None when the system cannot tell
    speed: int  # Mb/s, 0 when unknown


class Stop(NamedTuple):
    label: str
    value: str
    state: str


class Report(NamedTuple):
    stops: List[Stop]
    title: str
    detail: str = ""
    fault: bool = False
    action: str = ""


def format_speed(megabits: int) -> str:
    if megabits <= 0:
        return tr("Connected")
    if megabits >= 1000:
        return f"{megabits / 1000:g} Gb/s"
    return f"{megabits} Mb/s"


def format_rate(per_second: float) -> str:
    """Bytes per second as ``310 KB/s`` or ``4.2 MB/s``."""
    if per_second >= 1e6:
        return f"{per_second / 1e6:.1f} MB/s"
    return f"{per_second / 1e3:.0f} KB/s"


def format_delay(milliseconds: float) -> str:
    return "<1 ms" if milliseconds < 1 else f"{milliseconds:.0f} ms"


def _answer(label: str, milliseconds: Optional[float], missing: str = BAD) -> Stop:
    if milliseconds is not None:
        return Stop(label, format_delay(milliseconds), OK)
    return Stop(label, tr("No answer") if missing == BAD else "\u2013", missing)


def _offline(cables: List[Cable]) -> Report:
    stops = [
        Stop(tr("Cable") if cables else "Wi-Fi", tr("Disconnected"), BAD),
        Stop(tr("Router"), "\u2013", WAIT),
        Stop("DNS", "\u2013", WAIT),
        Stop(tr("Internet"), "\u2013", WAIT),
    ]
    if any(cable.plugged for cable in cables):
        return Report(
            stops,
            tr("The cable is not in use"),
            tr("It is plugged in, but its connection is turned off."),
            True,
            CONNECT,
        )
    if any(cable.plugged is None for cable in cables):
        detail = tr("Connect the cable, or join a Wi-Fi network below.")
        return Report(stops, tr("You are not connected"), detail, True, CONNECT)
    if cables:
        detail = tr("Plug it in, or join a Wi-Fi network below.")
        return Report(stops, tr("The cable is unplugged"), detail, True)
    return Report(
        stops, tr("You are not connected"), tr("Join a Wi-Fi network below."), True
    )


def diagnose(active, cables: List[Cable], results: Optional[Results]) -> Report:
    """``active`` is the ActiveConnection in use, or None; ``results`` is None
    until the first test ended."""
    if active is None:
        return _offline(cables)

    wifi = active.kind == "wifi"
    speed = next((c.speed for c in cables if c.device == active.device), 0)
    weak = wifi and active.signal is not None and active.signal < WEAK_SIGNAL
    slow = not wifi and 0 < speed <= SLOW_CABLE
    if wifi:
        value = tr("Connected") if active.signal is None else f"{active.signal}%"
        link = Stop("Wi-Fi", value, WARN if weak else OK)
    else:
        link = Stop(tr("Cable"), format_speed(speed), WARN if slow else OK)

    if results is None:
        waiting = [
            Stop(n, "\u2026", WAIT) for n in (tr("Router"), "DNS", tr("Internet"))
        ]
        return Report([link, *waiting], tr("Checking your connection\u2026"))

    router, dns, internet = results
    stops = [
        link,
        # Some routers never answer. That is no fault while something beyond does.
        _answer(
            tr("Router"), router, BAD if dns is None and internet is None else WAIT
        ),
        _answer("DNS", dns),
        _answer(tr("Internet"), internet),
    ]
    if dns is not None and internet is not None:
        if slow:
            detail = tr(
                "The cable only runs at {speed}. It may be damaged.",
                speed=format_speed(speed),
            )
            return Report(stops, tr("You are online"), detail)
        if weak:
            return Report(
                stops, tr("You are online"), tr("The Wi-Fi signal is weak here.")
            )
        return Report(stops, tr("You are online"))
    if internet is not None:
        return Report(
            stops,
            tr("Site names don't open"),
            tr("You have internet, but the DNS isn't answering."),
            True,
            RETRY,
        )
    if dns is not None:
        # Names come from the internet, so only the address tested is out of reach.
        stops[3] = Stop(tr("Internet"), tr("No answer"), WARN)
        return Report(
            stops,
            tr("Internet may be unstable"),
            tr("Site names work, but the test address isn't answering."),
            False,
            RETRY,
        )
    stops[2] = Stop("DNS", "\u2013", WAIT)
    if router is not None:
        return Report(
            stops,
            tr("Your router has no internet"),
            tr("Your PC is fine. Restart the router or call your provider."),
            True,
            RETRY,
        )
    stops[3] = Stop(tr("Internet"), "\u2013", WAIT)
    if not usable(active.gateway):
        return Report(
            stops,
            tr("The router gave no address"),
            tr("Restart the router, or disconnect and connect again."),
            True,
            RETRY,
        )
    return Report(
        stops,
        tr("Your router isn't answering"),
        tr("Move closer to it, or restart it.")
        if wifi
        else tr("Check the cable at both ends, or restart the router."),
        True,
        RETRY,
    )


def usable(value: str) -> bool:
    """Whether nmcli gave a value; it writes a missing one as ``--``."""
    return bool(value) and value != "--"


# ------------------------------------------------------------------ system


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""  # some files cannot be read while the device is off


def read_cables(root: str = NET_DIR) -> List[Cable]:
    """The wired network cards of the PC, without bridges and virtual ones."""
    cables = []
    for card in sorted(Path(root).glob("*")):
        if not (card / "device").exists() or (card / "phy80211").exists():
            continue
        if _read(card / "type") != "1":
            continue
        carrier = _read(card / "carrier")
        speed = _read(card / "speed")
        cables.append(
            Cable(
                card.name,
                carrier == "1" if carrier else None,
                max(int(speed), 0) if speed.lstrip("-").isdigit() else 0,
            )
        )
    return cables


def read_traffic(device: str, root: str = NET_DIR) -> Optional[tuple]:
    """Bytes received and sent by a device since it started."""
    folder = Path(root) / device / "statistics"
    received, sent = _read(folder / "rx_bytes"), _read(folder / "tx_bytes")
    return (int(received), int(sent)) if received and sent else None


# ------------------------------------------------------------------ probes


async def ping(address: str) -> Optional[float]:
    program = shutil.which("ping")
    if not program or not usable(address):
        return None
    try:
        process = await asyncio.create_subprocess_exec(
            program, "-n", "-c", "2", "-i", "0.3", "-W", "1", address,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )  # fmt: skip
        output, _ = await process.communicate()
    except OSError:
        return None
    times = [float(found) for found in _PING_TIME.findall(output.decode())]
    return min(times) if times else None


async def reach(address: str, port: int = 443) -> Optional[float]:
    """How long a server takes to accept a connection. Nothing is sent to it."""
    for _attempt in range(2):
        start = time.monotonic()
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(address, port), TIMEOUT
            )
        except (OSError, asyncio.TimeoutError):
            continue
        elapsed = (time.monotonic() - start) * 1000
        writer.close()
        return elapsed
    return None


async def knock(address: str) -> Optional[float]:
    """For a router that ignores pings: even a refused connection is an answer."""

    async def try_port(port: int) -> Optional[float]:
        start = time.monotonic()
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(address, port), TIMEOUT
            )
            writer.close()
        except ConnectionRefusedError:
            pass
        except (OSError, asyncio.TimeoutError):
            return None
        return (time.monotonic() - start) * 1000

    if not usable(address):
        return None
    times = await asyncio.gather(*(try_port(port) for port in (53, 80, 443)))
    return min((t for t in times if t is not None), default=None)


async def check_router(address: str) -> Optional[float]:
    answer = await ping(address)
    return answer if answer is not None else await knock(address)


def dns_query(name: str, query_id: int) -> bytes:
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
    header = struct.pack(">HHHHHH", query_id, 0x0100, 1, 0, 0, 0)
    return header + labels + b"\0" + struct.pack(">HH", 1, 1)


def dns_answered(reply: bytes, query_id: int) -> bool:
    """Whether a reply comes from working DNS: found, or known not to exist."""
    if len(reply) < 12:
        return False
    reply_id, flags = struct.unpack(">HH", reply[:4])
    return reply_id == query_id and bool(flags & 0x8000) and flags & 0xF in (0, 3)


def ask_dns(server: str, port: int = 53, timeout: float = TIMEOUT) -> Optional[float]:
    """Blocking. Asks for a name nobody asked before, so no cache can answer."""
    for _attempt in range(2):
        query_id = random.randrange(1 << 16)
        name = f"check-{random.randrange(1 << 32):08x}.{DNS_NAME}"
        try:
            family, kind, _, _, address = socket.getaddrinfo(
                server, port, type=socket.SOCK_DGRAM, flags=socket.AI_NUMERICHOST
            )[0]
            with socket.socket(family, kind) as connection:
                connection.settimeout(timeout)
                connection.connect(address)
                start = time.monotonic()
                connection.send(dns_query(name, query_id))
                if dns_answered(connection.recv(2048), query_id):
                    return (time.monotonic() - start) * 1000
        except OSError:
            continue
    return None


def look_up(name: str) -> Optional[float]:
    """Blocking. Finds a site through the system, as a browser would."""
    start = time.monotonic()
    try:
        socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM)
    except OSError:
        return None
    return (time.monotonic() - start) * 1000


async def _first_answer(checks, timeout: float) -> Optional[float]:
    """The first that is not None; the others are no longer waited for."""
    tasks = [asyncio.ensure_future(check) for check in checks]
    try:
        for next_one in asyncio.as_completed(tasks, timeout=timeout):
            answer = await next_one
            if answer is not None:
                return answer
    except asyncio.TimeoutError:
        pass
    finally:
        for task in tasks:
            task.cancel()
    return None


async def check_dns(servers: Sequence[str]) -> Optional[float]:
    """The delay of the DNS servers, or of the system's own lookup without one.

    Asking the servers gives the real delay, but some refuse a made-up name and
    some systems do not list them. DNS is only broken when no program can find
    a site either.
    """
    asked = asyncio.ensure_future(
        _first_answer(
            [asyncio.to_thread(ask_dns, server) for server in servers], LOOKUP_TIMEOUT
        )
    )
    found = await _first_answer(
        [asyncio.to_thread(look_up, name) for name in KNOWN_NAMES], LOOKUP_TIMEOUT
    )
    if found is not None and not asked.done():
        await asyncio.wait([asked], timeout=0.3)
    if found is not None and not asked.done():
        asked.cancel()
        return found
    answer = await asked
    return answer if answer is not None else found


async def check(gateway: str, servers: Sequence[str], address: str) -> Results:
    return Results(
        *await asyncio.gather(
            check_router(gateway), check_dns(servers), reach(address)
        )
    )
