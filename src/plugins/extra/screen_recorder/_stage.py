"""What the popover says and where it draws things. Nothing here touches GTK."""

import math
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

FRAME_RATES = (30, 60, 120)
COUNTDOWNS = (0, 3, 10)
# VAAPI quantizer, lower is better and makes bigger files
QUALITIES = ((30, "Small file"), (23, "Balanced"), (18, "High quality"))
FILE_PREFIX, FILE_SUFFIX = "jfshell-recording-", ".mp4"
QUIETEST_DB = 50.0

Rect = Tuple[int, int, int, int]


def monitor_rects(
    outputs: Sequence[Dict[str, Any]], width: int, height: int, gap: int = 6
) -> Dict[str, Rect]:
    """Where each monitor goes on the drawing, laid out as they are on the desk.

    Args:
        outputs: Monitors as the compositor IPC lists them.
        width, height: Size of the drawing.
        gap: Space left between two monitors that touch.

    Returns:
        ``{name: (x, y, width, height)}``, centred in the drawing.
    """
    boxes = {}
    for output in outputs:
        box = output.get("geometry") or {}
        if output.get("name") and box.get("width") and box.get("height"):
            boxes[str(output["name"])] = tuple(
                int(box.get(key) or 0) for key in ("x", "y", "width", "height")
            )
    if not boxes:
        return {}
    left = min(x for x, _, _, _ in boxes.values())
    top = min(y for _, y, _, _ in boxes.values())
    full_width = max(x + w for x, _, w, _ in boxes.values()) - left
    full_height = max(y + h for _, y, _, h in boxes.values()) - top
    scale = min(width / full_width, height / full_height)
    off_x = (width - full_width * scale) / 2
    off_y = (height - full_height * scale) / 2
    return {
        name: (
            round(off_x + (x - left) * scale + gap / 2),
            round(off_y + (y - top) * scale + gap / 2),
            max(1, round(w * scale - gap)),
            max(1, round(h * scale - gap)),
        )
        for name, (x, y, w, h) in boxes.items()
    }


def next_choice(choices: Sequence[int], current: int) -> int:
    """The choice after ``current``. A value of the user's own goes to the next
    bigger one."""
    if current in choices:
        return choices[(choices.index(current) + 1) % len(choices)]
    return next((c for c in sorted(choices) if c > current), min(choices))


def quality_label(crf: int) -> str:
    return dict(QUALITIES).get(crf, f"Quality {crf}")


def next_quality(crf: int) -> int:
    values = [value for value, _ in QUALITIES]
    return values[(values.index(crf) + 1) % len(values)] if crf in values else 23


def record_label(
    mode: str, output: Optional[str], monitors: int, window: Optional[str]
) -> str:
    """The words on the red button."""
    if mode == "region":
        return "Choose an area and record"
    if mode == "window":
        return f"Record {window}" if window else "No open windows"
    if output:
        return f"Record {output}"
    if monitors < 2:
        return "Record the screen"
    return "Record both monitors" if monitors == 2 else "Record all monitors"


def recording_title(
    output: Optional[str], window: Optional[str], region: bool
) -> str:
    """What is being recorded, for the page that shows it."""
    if region:
        return "Recording an area"
    return f"Recording {window or output or 'the screen'}"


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
