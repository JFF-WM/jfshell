"""Pure helpers of the desktop layer.

Everything here works on plain data (strings, tuples, dataclasses) and never
touches GTK or the file system, so the placement, sorting and selection rules
can be tested without a display.

The desktop is a grid of cells. Cells are numbered ``(column, row)`` from the
top left corner and filled column by column, top to bottom, like a classic
desktop.
"""

import os
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from src.shared.i18n import tr



Cell = Tuple[int, int]
Rect = Tuple[float, float, float, float]

SORT_KEYS = ("name", "size", "type", "modified")

# View presets: icon size in px.
VIEW_SIZES = {"large": 64, "medium": 48, "small": 32}
DEFAULT_ICON_SIZE = VIEW_SIZES["medium"]

# Metrics of one cell (px).
CELL_MIN_WIDTH = 72
CELL_SIDE_ROOM = 40
CELL_TOP_PAD = 8
CELL_GAP = 6
CELL_BOTTOM_PAD = 8
LABEL_LINE_HEIGHT = 17

_KIND_GROUP = {"system": 0, "dir": 1, "file": 2, "shortcut": 2}
_DIGITS = re.compile(r"(\d+)")

DIRECTIONS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


@dataclass(frozen=True)
class DesktopEntry:
    """One icon of the desktop.

    ``kind`` is ``"system"`` (home, trash), ``"dir"``, ``"file"`` or
    ``"shortcut"`` (a .desktop launcher). ``rank`` orders the system entries.
    """

    key: str
    name: str
    kind: str
    size: int = 0
    mtime: float = 0.0
    extension: str = ""
    rank: int = 0


@dataclass(frozen=True)
class Grid:
    """Size of the cell grid that fits an output."""

    cell_w: int
    cell_h: int
    cols: int
    rows: int
    margin: int


# --------------------------------------------------------------------------
# Sorting
# --------------------------------------------------------------------------


def natural_key(text: str) -> tuple:
    """Sort key that orders ``file2`` before ``file10`` and ignores case."""
    parts = _DIGITS.split(text.casefold())
    # Even positions are text, odd positions are the digit runs.
    return tuple(
        (0, int(part), "") if index % 2 else (1, 0, part)
        for index, part in enumerate(parts)
        if part
    )


def sort_entries(
    entries: Iterable[DesktopEntry], sort_by: str = "name"
) -> List[DesktopEntry]:
    """Entries in desktop order: system icons, then folders, then the rest.

    ``sort_by`` is one of SORT_KEYS; an unknown value sorts by name. Size sorts
    the smallest first, modified sorts the newest first.
    """

    def key(entry: DesktopEntry) -> tuple:
        group = _KIND_GROUP.get(entry.kind, 2)
        if entry.kind == "system":
            return (group, entry.rank, (), entry.key)
        name = natural_key(entry.name)
        if sort_by == "size" and entry.kind != "dir":
            return (group, entry.size, name, entry.key)
        if sort_by == "type":
            return (group, natural_key(entry.extension), name, entry.key)
        if sort_by == "modified":
            return (group, -entry.mtime, name, entry.key)
        return (group, 0, name, entry.key)

    return sorted(entries, key=key)


def view_name_for_size(size: int) -> str:
    """The view preset whose icon size is closest to ``size``."""
    return min(VIEW_SIZES, key=lambda name: abs(VIEW_SIZES[name] - size))


# --------------------------------------------------------------------------
# Grid
# --------------------------------------------------------------------------


def cell_size(icon_size: int, label_lines: int) -> Tuple[int, int]:
    """Width and height of one cell: an icon with its label under it."""
    width = max(icon_size + CELL_SIDE_ROOM, CELL_MIN_WIDTH)
    height = (
        CELL_TOP_PAD
        + icon_size
        + CELL_GAP
        + max(label_lines, 1) * LABEL_LINE_HEIGHT
        + CELL_BOTTOM_PAD
    )
    return width, height


def make_grid(
    width: int, height: int, icon_size: int, label_lines: int, margin: int
) -> Grid:
    """The grid that fits a ``width`` x ``height`` surface (at least 1 x 1)."""
    cell_w, cell_h = cell_size(icon_size, label_lines)
    cols = max(1, (width - 2 * margin) // cell_w)
    rows = max(1, (height - 2 * margin) // cell_h)
    return Grid(cell_w, cell_h, cols, rows, margin)


def cell_origin(grid: Grid, cell: Cell) -> Tuple[int, int]:
    """Top left corner (x, y) of a cell."""
    return grid.margin + cell[0] * grid.cell_w, grid.margin + cell[1] * grid.cell_h


def cell_at(grid: Grid, x: float, y: float) -> Cell:
    """The cell under a point, clamped to the grid."""
    col = int((x - grid.margin) // grid.cell_w)
    row = int((y - grid.margin) // grid.cell_h)
    return max(0, min(col, grid.cols - 1)), max(0, min(row, grid.rows - 1))


def _row_ok(grid: Grid, cell: Cell) -> bool:
    return cell[0] >= 0 and 0 <= cell[1] < grid.rows


def first_free_cell(grid: Grid, taken: Set[Cell]) -> Cell:
    """First free cell, column by column. Columns past the edge count too."""
    col = 0
    while True:
        for row in range(grid.rows):
            if (col, row) not in taken:
                return (col, row)
        col += 1


def nearest_free_cell(grid: Grid, target: Cell, taken: Set[Cell]) -> Cell:
    """The free cell closest to ``target`` (the target itself when it is free)."""
    target = (max(target[0], 0), min(max(target[1], 0), grid.rows - 1))
    if target not in taken:
        return target
    best: Optional[Tuple[int, int, int]] = None
    # A free cell always exists within len(taken) + 1 columns to the right.
    for radius in range(1, len(taken) + 3):
        found = False
        # Two rings are compared: the corner of ring r is farther away than
        # the edge of ring r + 1.
        for r in (radius, radius + 1):
            for dc in range(-r, r + 1):
                for dr in range(-r, r + 1):
                    if max(abs(dc), abs(dr)) != r:
                        continue
                    cell = (target[0] + dc, target[1] + dr)
                    if not _row_ok(grid, cell) or cell in taken:
                        continue
                    score = (dc * dc + dr * dr, cell[0], cell[1])
                    if best is None or score < best:
                        best = score
                        found = True
        if found and best is not None:
            return (best[1], best[2])
    return first_free_cell(grid, taken)


def assign_cells(
    grid: Grid,
    ordered: Sequence[str],
    saved: Dict[str, Cell],
    auto_arrange: bool,
) -> Tuple[Dict[str, Cell], Set[str]]:
    """Cell of every key.

    With ``auto_arrange`` the keys fill the grid in the given order and saved
    cells are ignored. Otherwise a key keeps its saved cell when it is still
    on the grid and free; a key with no saved cell takes the first free one,
    and a key whose saved cell is gone or taken moves to the nearest free cell.

    Returns ``(cells, fresh)``. ``fresh`` holds the keys that had no saved cell:
    the caller stores their new cell. Displaced keys are not in ``fresh``, so a
    window that is only small for a moment does not lose the saved layout.
    """
    cells: Dict[str, Cell] = {}
    taken: Set[Cell] = set()
    if auto_arrange:
        for key in ordered:
            cell = first_free_cell(grid, taken)
            cells[key] = cell
            taken.add(cell)
        return cells, set()

    pending: List[str] = []
    for key in ordered:
        cell = saved.get(key)
        if cell is not None and _row_ok(grid, cell) and cell not in taken:
            cells[key] = cell
            taken.add(cell)
        else:
            pending.append(key)

    fresh: Set[str] = set()
    for key in pending:
        cell = saved.get(key)
        if cell is None:
            placed = first_free_cell(grid, taken)
            fresh.add(key)
        else:
            placed = nearest_free_cell(grid, cell, taken)
        cells[key] = placed
        taken.add(placed)
    return cells, fresh


# --------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------


def navigate(cells: Dict[str, Cell], current: str, direction: str) -> Optional[str]:
    """The key an arrow key moves to from ``current``, or None.

    The target lies strictly in the direction of the arrow. A target on the
    same line wins over one that is off to the side.
    """
    if current not in cells or direction not in DIRECTIONS:
        return None
    vx, vy = DIRECTIONS[direction]
    col0, row0 = cells[current]
    best: Optional[Tuple[int, int, int, str]] = None
    for key, (col, row) in cells.items():
        if key == current:
            continue
        dc, dr = col - col0, row - row0
        along = dc * vx + dr * vy
        if along <= 0:
            continue
        across = abs(dr) if vx else abs(dc)
        score = (across * 4 + along, col, row, key)
        if best is None or score < best:
            best = score
    return best[3] if best else None


def range_between(ordered: Sequence[str], first: Optional[str], last: str) -> List[str]:
    """Keys from ``first`` to ``last`` in either direction, both included."""
    if last not in ordered:
        return []
    if first is None or first not in ordered:
        return [last]
    a, b = ordered.index(first), ordered.index(last)
    low, high = min(a, b), max(a, b)
    return list(ordered[low : high + 1])


def normalize_rect(x0: float, y0: float, x1: float, y1: float) -> Rect:
    """Rectangle (x, y, width, height) between two corners given in any order."""
    return min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)


def rubber_band_hits(rects: Dict[str, Rect], band: Rect) -> List[str]:
    """Keys whose rectangle touches the rubber band."""
    bx, by, bw, bh = band
    hits = []
    for key, (x, y, w, h) in rects.items():
        if x < bx + bw and bx < x + w and y < by + bh and by < y + h:
            hits.append(key)
    return hits


# --------------------------------------------------------------------------
# Names and file transfers
# --------------------------------------------------------------------------


def unique_name(base: str, taken: Iterable[str], ext: str = "") -> str:
    """``base`` + ``ext``, or ``base (2)`` + ``ext`` and so on until free."""
    used = set(taken)
    name = f"{base}{ext}"
    number = 2
    while name in used:
        name = f"{base} ({number}){ext}"
        number += 1
    return name


def split_rename(name: str, is_dir: bool) -> Tuple[str, str]:
    """``(stem, extension)`` of a name; the stem is what a rename selects."""
    if is_dir:
        return name, ""
    stem, ext = os.path.splitext(name)
    return stem, ext


def validate_new_name(new: str, old: str, existing: Iterable[str]) -> Optional[str]:
    """Why ``new`` cannot be a name, or None when it can."""
    if not new.strip():
        return tr("The name cannot be empty.")
    if "/" in new or "\0" in new:
        return tr("A name cannot contain a slash.")
    if new in (".", ".."):
        return tr("That name is not allowed.")
    if new != old and new in set(existing):
        return tr('An item named "{new}" already exists.', new=new)
    return None


def transfer_command(mode: str, sources: Sequence[str], dest_dir: str) -> List[str]:
    """Command that copies or moves ``sources`` into ``dest_dir``.

    ``mode`` is ``"copy"`` or ``"move"``. Sources already inside ``dest_dir``
    are left out, and a name that is taken gets a numbered backup instead of
    being overwritten silently. Returns an empty list when nothing is left.
    """
    dest = os.path.abspath(dest_dir)
    todo = [s for s in sources if os.path.dirname(os.path.abspath(s)) != dest]
    if not todo:
        return []
    program = ["mv"] if mode == "move" else ["cp", "-r"]
    return [*program, "--backup=numbered", "-t", dest, "--", *todo]


def window_covers_desktop(
    view: dict, workspace: Optional[int], output: Optional[str]
) -> bool:
    """Whether the jff window ``view`` hides the desktop of ``workspace``.

    A minimized or hidden window covers nothing. A sticky window is on every
    workspace. A window on another monitor does not cover the desktop of
    ``output``. An unknown ``workspace`` or ``output`` (None) filters nothing,
    so the desktop stays out of the way rather than showing over a window.
    """
    if not isinstance(view, dict):
        return False
    if view.get("minimized") or view.get("hidden"):
        return False
    if (
        workspace is not None
        and not view.get("sticky")
        and view.get("workspace") not in (None, workspace)
    ):
        return False
    view_output = view.get("output")
    if output and view_output and view_output != output:
        return False
    return True


def desktop_exposed(
    overview_open: bool,
    windows: Sequence[dict],
    workspace: Optional[int],
    output: Optional[str],
) -> bool:
    """Whether the desktop should be on screen.

    It shows only while the overview is closed and no window covers the
    current workspace, which is also the state of "show desktop" (every
    window minimized).
    """
    if overview_open:
        return False
    return not any(window_covers_desktop(w, workspace, output) for w in windows)


def exposed_in_snapshot(snapshot: dict, output: Optional[str]) -> bool:
    """:func:`desktop_exposed` for the monitor ``output``, from a jff snapshot.

    An overview on another monitor leaves this one alone, and so does the
    workspace another monitor shows (``workspaces { per-output }``).
    """
    overview = bool(snapshot.get("overview"))
    overview_on = snapshot.get("overview_output")
    if output and overview_on and overview_on != output:
        overview = False
    workspace = snapshot.get("workspace")
    for monitor in snapshot.get("outputs", []):
        if output and monitor.get("name") == output:
            workspace = monitor.get("workspace", workspace)
    return desktop_exposed(overview, snapshot.get("windows", []), workspace, output)
