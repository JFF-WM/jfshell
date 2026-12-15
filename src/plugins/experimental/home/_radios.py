"""Radio kill switches of the Home page's Airplane Mode tile.

State is read from /sys/class/rfkill (no root, no subprocess); the plugin
runs ``rfkill`` to change it.
"""

from pathlib import Path
from typing import NamedTuple

RFKILL_DIR = "/sys/class/rfkill"


class Radio(NamedTuple):
    """One rfkill switch: ``wlan``, ``bluetooth``, ``wwan``..."""

    kind: str
    blocked: bool


def read_radios(root: str = RFKILL_DIR) -> list[Radio]:
    """Every radio the kernel knows, empty when there is none."""
    radios = []
    for entry in sorted(Path(root).glob("rfkill*")):
        try:
            kind = (entry / "type").read_text().strip()
            soft = (entry / "soft").read_text().strip()
            hard = (entry / "hard").read_text().strip()
        except OSError:
            continue  # unplugged while reading
        radios.append(Radio(kind, "1" in (soft, hard)))
    return radios


def airplane_active(radios: list[Radio]) -> bool:
    """True when there are radios and all of them are blocked."""
    return bool(radios) and all(radio.blocked for radio in radios)


def enabled_kinds(radios: list[Radio]) -> list[str]:
    """Radio types that are on now, to be restored after airplane mode."""
    return sorted({radio.kind for radio in radios if not radio.blocked})
