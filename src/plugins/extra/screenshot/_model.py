"""Selections, files and choices of the screenshot tool. Nothing here touches GTK."""

import os
from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from src.shared.i18n import tr

Point = Tuple[float, float]

DELAYS = (0, 3, 5, 10)
EDIT, COPY, SAVE, BOTH = "edit", "copy", "save", "both"
AFTER = {
    EDIT: tr("Then edit"),
    COPY: tr("Then copy"),
    SAVE: tr("Then save"),
    BOTH: tr("Copy and save"),
}
SMALLEST = 4
GRIP = 9
PICTURES = (".png", ".jpg", ".jpeg", ".webp")


class Rect(NamedTuple):
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def holds(self, point: Point) -> bool:
        return self.x <= point[0] < self.right and self.y <= point[1] < self.bottom

    def within(self, bounds: "Rect") -> Optional["Rect"]:
        """The part inside ``bounds``, None when there is none."""
        return from_corners(
            (max(self.x, bounds.x), max(self.y, bounds.y)),
            (min(self.right, bounds.right), min(self.bottom, bounds.bottom)),
            ordered=True,
        )

    def pixels(self, scale_x: float, scale_y: float) -> "Rect":
        """The whole pixels it covers in a picture that is bigger by these factors."""
        x, y = round(self.x * scale_x), round(self.y * scale_y)
        right, bottom = round(self.right * scale_x), round(self.bottom * scale_y)
        return Rect(x, y, max(1, right - x), max(1, bottom - y))


def from_corners(a: Point, b: Point, ordered: bool = False) -> Optional[Rect]:
    if ordered and (b[0] <= a[0] or b[1] <= a[1]):
        return None
    x, y = min(a[0], b[0]), min(a[1], b[1])
    return Rect(x, y, max(a[0], b[0]) - x, max(a[1], b[1]) - y)


def clamp(point: Point, bounds: Rect) -> Point:
    return (
        min(max(point[0], bounds.x), bounds.right),
        min(max(point[1], bounds.y), bounds.bottom),
    )


def grip_at(rect: Rect, point: Point, reach: float = GRIP) -> str:
    """What a press at ``point`` takes: an edge or a corner (``n``, ``se``), ``move``
    inside, "" outside."""
    x, y = point
    if not (
        rect.x - reach <= x <= rect.right + reach
        and rect.y - reach <= y <= rect.bottom + reach
    ):
        return ""
    # The nearer of two edges, so a small one can still be made bigger.
    up, down = abs(y - rect.y), abs(y - rect.bottom)
    left, right = abs(x - rect.x), abs(x - rect.right)
    grip = ("n" if up <= down else "s") if min(up, down) <= reach else ""
    grip += ("w" if left <= right else "e") if min(left, right) <= reach else ""
    return grip or "move"


def dragged(rect: Rect, grip: str, by: Point, bounds: Rect) -> Rect:
    """``rect`` after ``grip`` was pulled; past the other side it turns over."""
    if grip == "move":
        x = min(max(rect.x + by[0], bounds.x), bounds.right - rect.width)
        y = min(max(rect.y + by[1], bounds.y), bounds.bottom - rect.height)
        return Rect(x, y, rect.width, rect.height)
    left, top, right, bottom = rect.x, rect.y, rect.right, rect.bottom
    left += by[0] if "w" in grip else 0
    right += by[0] if "e" in grip else 0
    top += by[1] if "n" in grip else 0
    bottom += by[1] if "s" in grip else 0
    return from_corners(clamp((left, top), bounds), clamp((right, bottom), bounds))


def window_rects(
    windows: Optional[Sequence[Dict[str, Any]]], output: Rect
) -> List[Rect]:
    """Where the windows are on a monitor, the topmost first, from its corner."""
    found = []
    for window in windows or ():
        box = window.get("geometry") or {}
        try:
            rect = Rect(*(float(box[key]) for key in ("x", "y", "width", "height")))
        except (KeyError, TypeError, ValueError):
            continue
        shown = rect.within(output)
        if shown:
            found.append(shown._replace(x=shown.x - output.x, y=shown.y - output.y))
    return found


def place_bar(
    rect: Rect, size: Tuple[float, float], bounds: Rect, gap: float = 12
) -> Tuple[int, int]:
    """Where the buttons of a selection go: below it, above it, or inside at the bottom."""
    width, height = size
    x = rect.x + rect.width / 2 - width / 2
    x = min(max(x, bounds.x + gap), max(bounds.x + gap, bounds.right - width - gap))
    y = rect.bottom + gap
    if y + height + gap > bounds.bottom:
        y = rect.y - gap - height
    if y < bounds.y + gap:
        y = min(rect.bottom, bounds.bottom) - gap - height
    return round(x), round(y)


def next_choice(choices: Sequence[Any], current: Any) -> Any:
    """The choice after ``current``, the first for one that is not offered."""
    choices = list(choices)
    if current not in choices:
        return choices[0]
    return choices[(choices.index(current) + 1) % len(choices)]


def new_path(folder: str, now: datetime) -> str:
    """A free file name, the kind jff gives its own screenshots."""
    stem = f"Screenshot from {now:%Y-%m-%d %H-%M-%S}"
    path, number = os.path.join(folder, f"{stem}.png"), 0
    while os.path.exists(path):
        number += 1
        path = os.path.join(folder, f"{stem} ({number}).png")
    return path


def recent_files(folder: str, limit: int) -> List[str]:
    """The last pictures in a folder, the newest first."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.lower().endswith(PICTURES) and entry.is_file():
                    info = entry.stat()
                    if info.st_size:
                        found.append((info.st_mtime, entry.path))
    except OSError:
        return []
    return [path for _, path in sorted(found, reverse=True)[:limit]]
