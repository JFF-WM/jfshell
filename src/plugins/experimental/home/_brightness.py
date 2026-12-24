"""Pure helpers of the brightness row of the Home page (jff ``brightness`` IPC).

jff answers in one of two shapes: a panel backlight reply with the real
``percent``, or a DDC/CI reply with ``"pending": true`` and no level.
"""

import re
from typing import Any, NamedTuple, Optional

from src.shared.i18n import tr



BACKLIGHT = "backlight"
DDC = "ddc"
ERROR = "error"

MIN_PERCENT = 1
MAX_PERCENT = 100


class BrightnessReply(NamedTuple):
    """What the panel needs from one reply."""

    kind: str  # BACKLIGHT, DDC or ERROR
    percent: Optional[int] = None  # real level, backlight replies only
    error: str = ""


def parse_reply(reply: Any) -> BrightnessReply:
    """Sort a reply into backlight (has ``percent``), DDC (``pending``) or error."""
    if not isinstance(reply, dict):
        return BrightnessReply(ERROR, error=tr("jff sent no reply"))
    if not reply.get("ok"):
        return BrightnessReply(
            ERROR, error=str(reply.get("error") or tr("brightness failed"))
        )
    percent = reply.get("percent")
    if isinstance(percent, (int, float)) and not isinstance(percent, bool):
        return BrightnessReply(BACKLIGHT, percent=clamp_percent(percent))
    if reply.get("pending"):
        return BrightnessReply(DDC)
    return BrightnessReply(
        ERROR, error=tr("jff sent a brightness reply without a level")
    )


def clamp_percent(value: Any) -> int:
    """A level the slider and ``brightness set`` accept: an int in 1..100."""
    try:
        number = round(float(value))
    except (TypeError, ValueError, OverflowError):
        return MAX_PERCENT
    return max(MIN_PERCENT, min(MAX_PERCENT, number))


def percent_label(percent: Optional[int], kind: Optional[str]) -> str:
    """Text next to the slider: the real level, a guess (DDC) or
    nothing while the level is unknown."""
    if percent is None:
        return ""
    if kind == DDC:
        return f"\u2248{percent}%"
    return f"{percent}%"


def average_level(levels: list) -> Optional[int]:
    """Level of the slider for all the displays: the average of the known ones."""
    known = [level for level in levels if level is not None]
    return clamp_percent(sum(known) / len(known)) if known else None


_CARD_PREFIX = re.compile(r"^card\d+-")


def short_monitor_name(name: str) -> str:
    """Row label of a monitor: ``card1-DP-1`` reads as ``DP-1``."""
    return _CARD_PREFIX.sub("", name) or name


def slider_monitors(backend: Optional[str], names: list) -> list:
    """Which sliders to show: one ``None`` row (no ``MONITOR``) for a backlight,
    which ignores the monitor, or when no monitor names are known; otherwise
    one row per monitor name."""
    if backend == BACKLIGHT or not names:
        return [None]
    return list(names)
