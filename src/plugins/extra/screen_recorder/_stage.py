"""What the popover says and where it draws things. Nothing here touches GTK."""

import math
import os
from typing import List, Optional, Sequence

from src.shared.i18n import tr



FRAME_RATES = (30, 60, 120)
COUNTDOWNS = (0, 3, 10)
# VAAPI quantizer, lower is better and makes bigger files
QUALITIES = ((30, tr("Small file")), (23, tr("Balanced")), (18, tr("High quality")))
FILE_PREFIX, FILE_SUFFIX = "jfshell-recording-", ".mp4"
QUIETEST_DB = 50.0


def next_choice(choices: Sequence[int], current: int) -> int:
    """The choice after ``current``. A value of the user's own goes to the next
    bigger one."""
    if current in choices:
        return choices[(choices.index(current) + 1) % len(choices)]
    return next((c for c in sorted(choices) if c > current), min(choices))


def quality_label(crf: int) -> str:
    return dict(QUALITIES).get(crf, tr("Quality {crf}", crf=crf))


def next_quality(crf: int) -> int:
    values = [value for value, _ in QUALITIES]
    return values[(values.index(crf) + 1) % len(values)] if crf in values else 23


def record_label(
    mode: str, output: Optional[str], monitors: int, window: Optional[str]
) -> str:
    """The words on the red button."""
    if mode == "region":
        return tr("Choose an area and record")
    if mode == "window":
        return tr("Record {window}", window=window) if window else tr("No open windows")
    if output:
        return tr("Record {output}", output=output)
    if monitors < 2:
        return tr("Record the screen")
    return tr("Record both monitors") if monitors == 2 else tr("Record all monitors")


def recording_title(
    output: Optional[str], window: Optional[str], region: bool
) -> str:
    """What is being recorded, for the page that shows it."""
    if region:
        return tr("Recording an area")
    return tr("Recording {window}", window=window or output or tr("the screen"))


def time_text(seconds: float) -> str:
    """``02:41``, ``1:02:41``."""
    total = max(0, int(seconds))
    hours, minutes = total // 3600, total // 60 % 60
    if hours:
        return f"{hours}:{minutes:02}:{total % 60:02}"
    return f"{minutes:02}:{total % 60:02}"


def size_text(size: float) -> str:
    """``184 MB``, ``2.1 GB``."""
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB" if size < 1e11 else f"{size / 1e9:.0f} GB"
    return f"{size / 1e6:.0f} MB"


def level_of(peak: float) -> float:
    """How far a level bar goes (0..1) for a peak of 0..1, the way ears hear it."""
    if peak <= 0:
        return 0.0
    return min(1.0, max(0.0, 1 + 20 * math.log10(peak) / QUIETEST_DB))


def recent_files(folder: str, limit: int) -> List[str]:
    """The last recordings in a folder, the newest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    names = [n for n in names if n.startswith(FILE_PREFIX) and n.endswith(FILE_SUFFIX)]
    found = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            info = os.stat(path)
        except OSError:
            continue
        if info.st_size:
            found.append((info.st_mtime, path))
    return [path for _, path in sorted(found, reverse=True)[:limit]]


def read_audio(setting: object) -> List[str]:
    """The ``audio`` setting as its parts: ``desktop``, ``mic`` or source names."""
    return str(setting or "").split()
