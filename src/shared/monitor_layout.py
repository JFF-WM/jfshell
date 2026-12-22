"""Draws the monitors to scale, the way they stand on the desk."""

from typing import Any, Dict, Sequence, Tuple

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
