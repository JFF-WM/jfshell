"""Choosing a region of a monitor to record, with ``slurp``.

``select_region`` runs ``slurp``; the rest is pure. A region is kept in the
logical coordinates of its monitor and turned into buffer pixels by
``region_pixels`` once the size of the captured picture is known.
"""

import math
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from ._recording import RecorderError

SLURP = "slurp"
# Output name, then the selection relative to that output, cropped to it.
SLURP_FORMAT = "%o\t%X %Y %W %H"
UNKNOWN_OUTPUT = "<unknown>"
# VAAPI encoders refuse very small pictures.
MIN_SIDE = 128


@dataclass(frozen=True)
class Region:
    """A rectangle of one monitor, in logical pixels.

    Attributes:
        output: Name of the monitor.
        x: Left edge, relative to the monitor.
        y: Top edge, relative to the monitor.
        width: Width.
        height: Height.
        output_width: Logical width of the monitor, 0 when not known yet.
        output_height: Logical height of the monitor, 0 when not known yet.
    """

    output: str
    x: int
    y: int
    width: int
    height: int
    output_width: int = 0
    output_height: int = 0


def parse_slurp(text: str) -> Region:
    """Read what ``slurp -f SLURP_FORMAT`` printed.

    Args:
        text: Output of slurp.

    Returns:
        The region, without the size of its monitor.

    Raises:
        RecorderError: The text is not a selection on a known monitor.
    """
    name, _, numbers = text.strip().partition("\t")
    try:
        x, y, width, height = (int(n) for n in numbers.split())
    except ValueError:
        raise RecorderError(f"unexpected answer from slurp: {text.strip()!r}") from None
    if not name or name == UNKNOWN_OUTPUT:
        raise RecorderError("slurp could not tell which monitor was selected")
    if width < 1 or height < 1:
        raise RecorderError("the selected region is empty")
    return Region(name, x, y, width, height)


def region_pixels(region: Region, size: Tuple[int, int]) -> Tuple[int, int, int, int]:
    """The part of the captured picture that a region covers.

    Args:
        region: Selection, with the logical size of its monitor.
        size: Width and height of the monitor's captured picture, in pixels.

    Returns:
        ``(x, y, width, height)`` in pixels, inside the picture, with even sides.

    Raises:
        RecorderError: The monitor size is unknown or the region is too small.
    """
    if region.output_width < 1 or region.output_height < 1:
        raise RecorderError(f"the size of monitor {region.output} is not known")
    spans = []
    for start, length, logical, pixels in (
        (region.x, region.width, region.output_width, size[0]),
        (region.y, region.height, region.output_height, size[1]),
    ):
        first = min(max(start * pixels // logical, 0), pixels)
        last = min(max(math.ceil((start + length) * pixels / logical), 0), pixels)
        spans.append((first, (last - first) // 2 * 2))
    (x, width), (y, height) = spans
    if width < MIN_SIDE or height < MIN_SIDE:
        raise RecorderError(
            f"the region is {width}x{height} pixels, "
            f"select at least {MIN_SIDE}x{MIN_SIDE}"
        )
    return x, y, width, height


def find_slurp(
    which: Optional[Callable[[str], Optional[str]]] = None,
) -> Optional[str]:
    """Path of ``slurp`` in PATH, None when it is not installed."""
    lookup = which if which is not None else shutil.which
    return lookup(SLURP)


def select_region(
    slurp: str,
    run: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run,
) -> Optional[Region]:
    """Let the user drag a rectangle with slurp.

    Args:
        slurp: Path of the ``slurp`` executable.
        run: ``subprocess.run`` look-alike.

    Returns:
        The region, None when the user cancelled.

    Raises:
        RecorderError: slurp could not run or failed.
    """
    try:
        result = run([slurp, "-f", SLURP_FORMAT], capture_output=True, text=True)
    except OSError as err:
        raise RecorderError(f"slurp could not run: {err}") from None
    if result.returncode != 0:
        why = (result.stderr or "").strip()
        if not why or "cancel" in why.lower():
            return None
        raise RecorderError(f"slurp failed: {why}")
    return parse_slurp(result.stdout)
