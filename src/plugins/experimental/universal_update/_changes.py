"""What an update changes, told from the names and version numbers alone.

Pure functions: no subprocess, no GTK.
"""

import re
from datetime import date, datetime
from typing import Iterable, NamedTuple



from src.shared.i18n import tr

from ._parse import Update

NEW = "new"
FIX = "fix"
REBUILT = "rebuilt"
OTHER = "other"

_RELEASE = re.compile(r"^(.+?)(?:-([^-]+)|_(\d+))$")
_SEPARATORS = re.compile(r"[.\-_+~]")
# Packages that only take effect after a restart.
_RESTART = re.compile(
    r"^(linux(-(lts|zen|hardened|rt|rt-lts|mainline|image|firmware|cachyos|xanmod)\b.*)?"
    r"|kernel(-core|-default|-modules)?|nvidia\b.*|(amd|intel)-ucode|mesa|systemd|glibc|libc6"
    r"|dbus|dbus-broker)$"
)
_NOT_RESTART = re.compile(r"-(headers|docs|tools|devel|dev|settings|utils)$")


class Versions(NamedTuple):
    """How to write a change: ``old`` → ``kept`` + ``changed``."""

    old: str
    kept: str
    changed: str


def _split(version: str) -> tuple[str, str, str]:
    """``1:2.3-4`` -> ``("1", "2.3", "4")``: epoch, version and package release."""
    epoch, colon, rest = version.partition(":")
    if not (colon and epoch.isdigit()):
        epoch, rest = "0", version
    m = _RELEASE.match(rest)
    return (epoch, m.group(1), m.group(2) or m.group(3)) if m else (epoch, rest, "")


def kind(update: Update) -> str:
    """``NEW`` when one of the first two numbers changes, ``FIX`` when a later one
    does, ``REBUILT`` when only the package release does."""
    if not update.old:
        return OTHER
    old_epoch, old, _ = _split(update.old)
    new_epoch, new, _ = _split(update.new)
    if old_epoch != new_epoch:
        return NEW
    if old == new:
        return REBUILT
    return NEW if _SEPARATORS.split(old)[:2] != _SEPARATORS.split(new)[:2] else FIX


def versions(update: Update) -> Versions:
    """The versions without the parts that did not change, split where they differ."""
    old, new = update.old, update.new
    if not old:
        return Versions("", new, "")
    old_epoch, old_version, _ = _split(old)
    new_epoch, new_version, _ = _split(new)
    if old_epoch == new_epoch and old_version != new_version:
        old, new = old_version, new_version
    start = 0
    for m in _SEPARATORS.finditer(new):
        if old[: m.end()] != new[: m.end()]:
            break
        start = m.end()
    return Versions(old, new[:start], new[start:])


def needs_restart(names: Iterable[str]) -> list[str]:
    """The packages among ``names`` that ask for a restart."""
    return [n for n in names if _RESTART.match(n) and not _NOT_RESTART.search(n)]


def format_size(size: int) -> str:
    megabytes = size / 1_000_000
    if megabytes < 1:
        return tr("less than 1 MB")
    if megabytes < 1000:
        return f"{megabytes:.0f} MB"
    return f"{megabytes / 1000:.1f} GB"


def format_day(day: date, today: date) -> str:
    days = (today - day).days
    if days <= 0:
        return tr("today")
    return tr("yesterday") if days == 1 else tr("{days} days ago", days=days)


def format_time(moment: datetime, now: datetime) -> str:
    return moment.strftime("%H:%M" if moment.date() == now.date() else "%x %H:%M")
