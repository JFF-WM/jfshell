"""Grouping model for the dock taskbar.

Pure functions and plain data only: no GTK, no IPC and no config access, so
the module can be imported and tested without a compositor. The plugin feeds
it the pinned launchers and the window list and gets back the ordered
entries the bar has to show.

Every running window belongs to exactly one entry. A window goes to the first
pinned launcher it matches, otherwise to a group of its own application, so
the bar never shows a lone window and never shows a window title. The windows of
a jff container are the exception: they are shown together, as one entry of kind
``BOX`` with a tab per window.
"""

import os
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_FIELD_CODE = re.compile(r"\s*%[fFuUdDnNickvm]")
# Programs that only run other programs: their name says nothing about the app.
_INTERPRETER = re.compile(
    r"^(python[\d.]*|pypy[\d.]*|node(js)?|java|ruby|perl|php|env|sh|bash|dash|zsh|fish)$"
)

SEPARATOR = "separator"
APP = "app"
BOX = "container"

# A container with fewer windows than this shows as plain icons.
BOX_MIN_WINDOWS = 2
# Most tabs an open capsule draws at full size, and most cells of its small grid.
BOX_FULL_TABS = 4
BOX_GRID_CELLS = 10

# The two parts of the bar a drop can land in (see drop_slot).
PINNED = "pinned"
UNPINNED = "unpinned"


@dataclass
class Entry:
    """One button (or separator) of the bar."""

    key: str
    kind: str = APP
    # The pinned launcher config ({"id", "cmd", "icon", ...}); None when unpinned.
    item: dict | None = None
    # Position of ``item`` in the saved launcher list (-1 when unpinned).
    index: int = -1
    # App id of the running windows, or what the launcher stands for.
    app_id: str = ""
    views: list = field(default_factory=list)
    # Windows of the app that sit in a container (shown there, not here).
    contained: list = field(default_factory=list)
    # Of a container (kind BOX): its name, one Entry per window in tab order, the
    # id of the window in front, and whether its capsule is unfolded.
    name: str = ""
    tabs: list = field(default_factory=list)
    front: object = None
    opened: bool = False

    @property
    def pinned(self) -> bool:
        return self.item is not None

    @property
    def running(self) -> bool:
        return bool(self.views)

    @property
    def focused(self) -> bool:
        return any(v.get("is_focused") for v in self.views)

    def cards(self, limit: int | None = None) -> list:
        """The windows of an application that get a thumbnail of their own.

        Those shown in a capsule come last, one each: the capsule already has the
        picture of the whole container.
        """
        found = preview_views(self.views) + self.contained
        return found[:limit] if limit else found

    @property
    def front_view(self) -> dict:
        """The window of a container that is in front (its shown tab)."""
        return next((v for v in self.views if v.get("id") == self.front), self.views[0])

    @property
    def hidden(self) -> bool:
        """Whether the launcher is set to live in the revealer (``"hidden": true``)."""
        return self.item is not None and bool(self.item.get("hidden"))

    @property
    def stashed(self) -> bool:
        """Whether the button sits in the revealer: hidden, with no window open.

        A hidden launcher whose app is running stays on the bar, and goes back
        to the revealer once its last window is gone.
        """
        return self.hidden and not self.running


def norm(value: object) -> str:
    """Lower-cased identifier with everything but letters and digits removed."""
    if not isinstance(value, str):
        return ""
    return _NON_ALNUM.sub("", value.lower())


def key_variants(value: object) -> set[str]:
    """Keys one identifier can be matched by: the whole name and its last dotted part.

    ``org.gnome.Nautilus`` gives ``orggnomenautilus`` and ``nautilus``, so a
    launcher called ``nautilus`` finds the windows of that application.
    """
    if not isinstance(value, str) or not value.strip():
        return set()
    text = value.strip()
    if text.lower().endswith(".desktop"):
        text = text[: -len(".desktop")]
    keys = {norm(text)}
    if "." in text:
        keys.add(norm(text.rsplit(".", 1)[-1]))
    keys.discard("")
    return keys


def command_name(cmd: object) -> str:
    """The program a launcher command starts.

    Leading ``VAR=value`` assignments and ``env`` are skipped, and
    ``flatpak run [options] <app>`` gives the app id.
    """
    if not isinstance(cmd, str) or not cmd.strip():
        return ""
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        tokens = cmd.split()
    i = 0
    while i < len(tokens) and (
        tokens[i] == "env" or _ENV_ASSIGNMENT.match(tokens[i]) is not None
    ):
        i += 1
    if i >= len(tokens):
        return ""
    program = os.path.basename(tokens[i])
    rest = tokens[i + 1 :]
    if program == "flatpak" and "run" in rest:
        after = rest[rest.index("run") + 1 :]
        return next((t for t in after if not t.startswith("-")), "")
    return program


def strip_field_codes(commandline: str) -> str:
    """Removes the ``%U``-style placeholders of a desktop entry ``Exec`` line."""
    return _FIELD_CODE.sub("", commandline or "").strip()


def view_app_id(view: dict) -> str:
    """The app id of a window dict (jff reports it as ``app_id`` and ``app-id``)."""
    return view.get("app_id") or view.get("app-id") or ""


def pinned_keys(item: dict) -> set[str]:
    """Keys that tie a launcher to its windows.

    An explicit ``app_id`` (a string or a list) wins. Without one the launcher
    id and the program of its command are used.
    """
    explicit = item.get("app_id")
    if explicit:
        names = explicit if isinstance(explicit, (list, tuple)) else [explicit]
        keys: set[str] = set()
        for name in names:
            keys |= key_variants(name)
        return keys
    return key_variants(item.get("id")) | key_variants(command_name(item.get("cmd")))


def build_entries(
    pinned: list,
    views: list,
    order: list,
    show_unpinned: bool = True,
    extra_keys: dict | None = None,
    boxes: list | None = None,
) -> tuple[list[Entry], list[str]]:
    """Builds the ordered entries of the bar.

    Args:
        pinned: Launcher configs in saved order; ``{"type": "separator"}`` items
            are kept as separators.
        views: Valid window dicts from the compositor.
        order: Keys of the unpinned groups from the previous call, so groups keep
            their place while apps come and go.
        show_unpinned: Whether running apps without a launcher get a button.
        extra_keys: ``app_id`` -> additional match keys (from desktop entries).
        boxes: The containers to show as one entry each (from group_boxes).

    Returns:
        ``(entries, order)``: the entries pinned first and unpinned groups after
        them (a separator between the two parts), and the order to pass back in.
    """
    extra = extra_keys or {}
    head: list[Entry] = []
    launchers: list[tuple[Entry, set[str]]] = []
    for index, item in enumerate(pinned):
        if not isinstance(item, dict):
            continue
        if item.get("type") == SEPARATOR:
            head.append(Entry(key=f"sep:{index}", kind=SEPARATOR, index=index))
            continue
        entry = Entry(
            key=f"pin:{index}:{item.get('id', '')}",
            item=item,
            index=index,
            app_id=str(item.get("app_id") or item.get("id") or ""),
        )
        head.append(entry)
        launchers.append((entry, pinned_keys(item)))

    groups: dict[str, Entry] = {}
    box_of = {}
    for box in boxes or ():
        for view in box.views:
            box_of[view.get("id")] = box
    tab_of = {}
    for view in views:
        app_id = view_app_id(view)
        keys = key_variants(app_id) | set(extra.get(app_id, ()))
        owner = next((e for e, k in launchers if keys & k), None)
        box = box_of.get(view.get("id"))
        if box is not None:
            groups.setdefault(box.key, box)
            tab_of[view.get("id")] = Entry(
                key=f"tab:{view.get('id')}",
                item=owner.item if owner is not None else None,
                index=owner.index if owner is not None else -1,
                app_id=app_id,
                views=[view],
            )
            if owner is not None:
                owner.contained.append(view)
        elif owner is not None:
            owner.views.append(view)
            owner.app_id = app_id
        elif show_unpinned:
            key = f"app:{norm(app_id) or app_id}"
            group = groups.get(key)
            if group is None:
                group = groups[key] = Entry(key=key, app_id=app_id)
            group.views.append(view)

    for box in boxes or ():
        box.tabs = [tab_of[v["id"]] for v in box.views if v.get("id") in tab_of]

    new_order = [k for k in order if k in groups] + [k for k in groups if k not in order]
    tail = [groups[k] for k in new_order]

    entries = head
    if tail:
        if any(e.kind == APP for e in head) and head[-1].kind != SEPARATOR:
            entries = head + [Entry(key="sep:auto", kind=SEPARATOR)]
        entries = entries + tail
    return entries, new_order


def count_text(count: int, limit: int = 9) -> str:
    """The number on the badge of an icon: how many windows the app has, ``9+`` past ``limit``."""
    return str(count) if count <= limit else f"{limit}+"


def state_flags(views: list) -> tuple[bool, bool]:
    """Whether any window of a group is always on top, and whether any is sticky.

    jff reports both as the boolean keys ``always-on-top`` and ``sticky`` of a
    window dict. A missing key or a ``None`` value counts as off, and items
    that are not dicts are ignored, so an empty group gives ``(False, False)``.
    """
    atop = False
    sticky = False
    for view in views or ():
        if not isinstance(view, dict):
            continue
        atop = atop or bool(view.get("always-on-top"))
        sticky = sticky or bool(view.get("sticky"))
    return atop, sticky


def frozen_flags(views: list) -> tuple[bool, bool]:
    """Whether every window of a group is frozen, and whether any is.

    jff pauses the process of a window it freezes and reports that as the
    boolean key ``frozen`` of the window dict. A missing key or a ``None``
    value counts as not frozen, and items that are not dicts are ignored, so
    an empty group gives ``(False, False)``.
    """
    items = [v for v in views or () if isinstance(v, dict)]
    flags = [bool(v.get("frozen")) for v in items]
    return bool(flags) and all(flags), any(flags)


TRANSIENT_PREFIX = "TRANSIENT"


def transient_flag(views: list) -> bool:
    """Whether any window of a group is on a transient output.

    jff names the outputs made with ``output create`` ``TRANSIENT-<n>`` and
    reports a window's output as the ``output`` key of its dict. A missing key
    or a ``None`` value counts as a real output, and items that are not dicts
    are ignored.
    """
    for view in views or ():
        if not isinstance(view, dict):
            continue
        output = view.get("output")
        if isinstance(output, str) and output.startswith(TRANSIENT_PREFIX):
            return True
    return False


def container_id(view):
    """The jff container id of a window dict, or None when it is in no container."""
    container = view.get("container") if isinstance(view, dict) else None
    if isinstance(container, dict):
        return container.get("id")
    return None


def ordered_ids(ids, known=(), reported=None):
    """The window ids of a container in tab order.

    ``reported`` is the order jff gives, which it only does for the containers
    on the shown workspace. Without it the order seen last (``known``) stands.
    Ids that neither has go last.
    """
    base = reported or known or ()
    placed = [i for i in base if i in ids]
    return placed + sorted(i for i in ids if i not in placed)


def group_boxes(views, reported=(), memory=None, opened=None):
    """The containers of the bar, as entries of kind ``BOX`` (without their tabs).

    Args:
        views: Valid window dicts from the compositor.
        reported: What jff's ``containers`` command lists.
        memory: Container id -> ``{"order", "front"}`` of the last call, updated
            here, so a container on another workspace keeps its tabs in place.
        opened: Id of the container whose capsule is unfolded.
    """
    memory = {} if memory is None else memory
    members: dict = {}
    for view in views:
        cid = container_id(view)
        if cid is not None:
            members.setdefault(cid, []).append(view)
    for cid in [c for c in memory if c not in members]:
        del memory[cid]
    told = {c.get("id"): c for c in reported or () if isinstance(c, dict)}
    boxes = []
    for cid, group in members.items():
        if len(group) < BOX_MIN_WINDOWS:
            continue
        by_id = {v["id"]: v for v in group}
        info = told.get(cid) or {}
        last = memory.get(cid, {})
        order = ordered_ids(by_id, last.get("order"), info.get("windows"))
        focused = next((v["id"] for v in group if v.get("is_focused")), None)
        candidates = (focused, info.get("focused"), last.get("front"), order[0])
        front = next(i for i in candidates if i in by_id)
        memory[cid] = {"order": order, "front": front}
        boxes.append(
            Entry(
                key=f"box:{cid}",
                kind=BOX,
                name=str((group[0]["container"].get("name")) or "").strip(),
                views=[by_id[i] for i in order],
                front=front,
                opened=cid == opened,
            )
        )
    return boxes


def box_is_tiled(views):
    """Whether a container shows its windows side by side, not as tabs.

    jff does not say which, but the tabs of a container all have the same place.
    """
    places = {
        tuple((v.get("geometry") or {}).get(k) for k in ("x", "y", "width", "height"))
        for v in views
    }
    return len(places) > 1


def tile_places(views, room, gap=6):
    """Where the windows of a tiled container go in a picture of it.

    Returns ``(size, {window id: (x, y, width, height)})``, the size within
    ``room``, or None when the windows are not side by side.
    """
    boxes = {}
    for view in views:
        geometry = view.get("geometry") or {}
        box = tuple(geometry.get(k) or 0 for k in ("x", "y", "width", "height"))
        if box[2] <= 0 or box[3] <= 0:
            return None
        boxes[view.get("id")] = box
    if len(boxes) < 2:
        return None
    found = list(boxes.values())
    for i, (ax, ay, aw, ah) in enumerate(found):
        for bx, by, bw, bh in found[i + 1 :]:
            over_x = min(ax + aw, bx + bw) - max(ax, bx)
            over_y = min(ay + ah, by + bh) - max(ay, by)
            if over_x > 8 and over_y > 8:
                return None
    left, top = min(b[0] for b in found), min(b[1] for b in found)
    width = max(b[0] + b[2] for b in found) - left
    height = max(b[1] + b[3] for b in found) - top
    scale = min(room[0] / width, room[1] / height)

    def edges(start, length, origin, whole):
        first = round((start - origin) * scale)
        last = round((start + length - origin) * scale)
        # The gap between two tiles is the same everywhere; none at the rim.
        first += gap // 2 if start - origin > 8 else -first
        end = origin + whole
        last = round(whole * scale) if end - start - length <= 8 else last - gap // 2
        return first, max(1, last - first)

    places = {}
    for view_id, (x, y, w, h) in boxes.items():
        px, pw = edges(x, w, left, width)
        py, ph = edges(y, h, top, height)
        places[view_id] = (px, py, pw, ph)
    return (round(width * scale), round(height * scale)), places


def container_choices(views, view):
    """Where ``view`` can go: ``(containers, windows)``.

    The containers it is not in, as ``(id, name, their windows)``, and the windows in
    no container, to start one with.
    """
    here = container_id(view)
    members: dict = {}
    loose = []
    for other in views:
        cid = container_id(other)
        if other.get("id") == view.get("id"):
            continue
        if cid is None:
            loose.append(other)
        elif cid != here:
            members.setdefault(cid, []).append(other)
    containers = [
        (cid, str(group[0]["container"].get("name") or "").strip(), group)
        for cid, group in members.items()
    ]
    return containers, loose


def opened_box(views, current):
    """Id of the container that is in use, whose capsule is unfolded.

    With no window focused (a panel popover has the keyboard) it stays the one it
    was, so the bar does not move under the pointer.
    """
    focused = next((v for v in views if v.get("is_focused")), None)
    return current if focused is None else container_id(focused)


def grid_cells(count, limit=BOX_GRID_CELLS):
    """``(icons, rest, columns)`` of the two rows of small icons of a capsule.

    Past ``limit`` the last cell says how many windows are left out (``rest``).
    """
    icons = count if count <= limit else limit - 1
    cells = min(count, limit)
    return icons, count - icons, (cells + 1) // 2


def any_audio(views, flags):
    """(playing, muted) of a group, from the flags of its windows by id."""
    found = [flags[v.get("id")] for v in views if v.get("id") in flags]
    playing = any(p for p, _ in found)
    return playing, not playing and any(m for _, m in found)


def card_audio(views, flags, limit=None):
    """(playing, muted) of each thumbnail, by the id of the window that stands for it.

    ``flags`` maps a window id to its (playing, muted), windows without sound
    left out. A container is drawn as one thumbnail, so its card takes the sound
    of every window in the container: playing when any of them is audible,
    muted when they all are. Cards without sound are left out.
    """
    items = [v for v in views or () if isinstance(v, dict)]
    result = {}
    for card in preview_views(items, limit):
        cid = container_id(card)
        members = (
            [card] if cid is None else [v for v in items if container_id(v) == cid]
        )
        found = [flags[v.get("id")] for v in members if v.get("id") in flags]
        playing = any(p for p, _ in found)
        muted = not playing and any(m for _, m in found)
        if playing or muted:
            result[card.get("id")] = (playing, muted)
    return result


def preview_views(views, limit=None):
    """The windows to draw a thumbnail for, one per jff container.

    jff draws a whole container as one picture, so every window of a container
    would give the same thumbnail: only one of them is kept (the focused one
    when there is one, else the first). Windows outside any container keep
    their own thumbnail. Order follows the first window of each container;
    ``limit`` is applied after the grouping.
    """
    items = [v for v in views or () if isinstance(v, dict)]
    chosen = {}
    for view in items:
        cid = container_id(view)
        if cid is None:
            continue
        current = chosen.get(cid)
        if current is None or (view.get("is_focused") and not current.get("is_focused")):
            chosen[cid] = view
    result, seen = [], set()
    for view in items:
        cid = container_id(view)
        if cid is None:
            result.append(view)
        elif cid not in seen:
            seen.add(cid)
            result.append(chosen[cid])
    return result[:limit] if limit else result


def moved(items: list, index: int, step: int) -> list:
    """A copy of ``items`` with the item at ``index`` moved ``step`` places."""
    target = index + step
    if not (0 <= index < len(items) and 0 <= target < len(items)):
        return list(items)
    result = list(items)
    result.insert(target, result.pop(index))
    return result


def moved_to(items: list, index: int, slot: int) -> list:
    """A copy of ``items`` with the item at ``index`` moved to the gap ``slot``.

    Gaps count in the original list: ``0`` is before the first item and
    ``len(items)`` after the last one, so the gaps on both sides of the item
    itself leave the list as it is. Out of range slots are clamped.
    """
    if not 0 <= index < len(items):
        return list(items)
    slot = max(0, min(slot, len(items)))
    result = list(items)
    item = result.pop(index)
    if slot > index:
        slot -= 1
    result.insert(slot, item)
    return result


def drop_slot(
    entries: list[Entry],
    order: list,
    pinned_count: int,
    target_key: str,
    after: bool,
) -> tuple[str, int] | None:
    """Where a drop next to an entry lands.

    Args:
        entries: What the bar shows (from build_entries).
        order: The unpinned group order (from build_entries).
        pinned_count: Length of the launcher list ``entries`` was built from.
        target_key: Key of the entry the drop is next to.
        after: Whether the drop is after (right of) that entry.

    Returns:
        ``(PINNED, gap in the launcher list)`` or ``(UNPINNED, gap in order)``;
        None when the target is not on the bar.
    """
    target = next((e for e in entries if e.key == target_key), None)
    if target is None:
        return None
    step = 1 if after else 0
    if target.index >= 0:
        # A launcher or a separator saved in the launcher list.
        return PINNED, target.index + step
    if target.kind == SEPARATOR:
        # The automatic separator between the launchers and the other apps.
        return (UNPINNED, 0) if after else (PINNED, pinned_count)
    if target_key in order:
        return UNPINNED, order.index(target_key) + step
    return UNPINNED, len(order)


def apply_drop(
    pinned: list,
    order: list,
    entries: list[Entry],
    source_key: str,
    target_key: str,
    after: bool,
    make_item: Callable[[Entry], dict | None] | None = None,
) -> tuple[list, list]:
    """The launcher list and group order after an icon is dropped somewhere.

    * A launcher moves within the launchers. Dropped among the other apps it
      stays pinned and goes last, so a drag never unpins anything.
    * An unpinned app dropped among the launchers is pinned at that place,
      when ``make_item`` gives a launcher for it; otherwise (no command to
      start it, or a launcher that already matches it) it goes first among
      the other apps.
    * An unpinned app dropped among the other apps changes their order.

    Args:
        pinned: The launcher list ``entries`` was built from.
        order: The unpinned group order ``entries`` was built with.
        entries: What the bar shows.
        source_key: Key of the dragged entry.
        target_key: Key of the entry it was dropped next to.
        after: Whether it was dropped after that entry.
        make_item: Builds the launcher config of an unpinned entry, or None.

    Returns:
        ``(pinned, order)``: new lists; equal to the inputs when nothing moves.
    """
    source = next((e for e in entries if e.key == source_key), None)
    slot = drop_slot(entries, order, len(pinned), target_key, after)
    if source is None or source.kind == SEPARATOR or slot is None:
        return list(pinned), list(order)
    part, gap = slot
    if source.pinned:
        if part == UNPINNED:
            gap = len(pinned)
        return moved_to(pinned, source.index, gap), list(order)
    if part == PINNED:
        item = make_item(source) if make_item is not None else None
        if item is not None:
            added = with_pinned(pinned, item, at=gap)
            if len(added) > len(pinned):
                return added, [k for k in order if k != source_key]
        gap = 0
    if source_key not in order:
        return list(pinned), list(order)
    return list(pinned), moved_to(order, order.index(source_key), gap)


def without(items: list, index: int) -> list:
    """A copy of ``items`` without the item at ``index``."""
    return [item for i, item in enumerate(items) if i != index]


def with_pinned(items: list, item: dict, at: int | None = None) -> list:
    """A copy of ``items`` with ``item`` added, unless a launcher already matches it.

    The item is appended, or inserted at index ``at`` when it is given.
    """
    keys = pinned_keys(item)
    for existing in items:
        if (
            isinstance(existing, dict)
            and existing.get("type") != SEPARATOR
            and keys & pinned_keys(existing)
        ):
            return list(items)
    if at is None:
        return [*items, item]
    result = list(items)
    result.insert(max(0, min(at, len(result))), item)
    return result


def with_hidden(items: list, index: int, hidden: bool) -> list:
    """A copy of ``items`` with the launcher at ``index`` hidden or shown again.

    A hidden launcher carries ``"hidden": True``; showing it again removes the
    key, so the saved config goes back to what it was. Separators, items that
    are not dicts and indexes out of range leave the list as it is.
    """
    result = list(items)
    if not 0 <= index < len(result):
        return result
    item = result[index]
    if not isinstance(item, dict) or item.get("type") == SEPARATOR:
        return result
    if hidden:
        result[index] = {**item, "hidden": True}
    else:
        result[index] = {k: v for k, v in item.items() if k != "hidden"}
    return result


def command_from_cmdline(raw: bytes | str) -> str:
    """The command that started a process, from its ``/proc/<pid>/cmdline``.

    Used to pin an app that has no desktop entry. Only the program itself is
    kept (not its arguments, which may be a file the app was opened with).
    Gives ``""`` when the program is an interpreter (``python``, ``bash``...),
    since that would not start this app, or a relative path with a directory.
    """
    text = raw.decode(errors="replace") if isinstance(raw, bytes) else raw
    parts = [p for p in text.split("\0") if p]
    if not parts:
        return ""
    program = parts[0]
    if _INTERPRETER.match(os.path.basename(program)):
        return ""
    if "/" in program and not os.path.isabs(program):
        return ""
    return shlex.quote(program)


def window_icon(views: list) -> str:
    """The icon the windows of an app brought along, or ``""`` when none did.

    jff lists it per window as ``{"name": ..., "path": ...}``. A path to a file
    that exists comes before a theme icon name.
    """
    icons = [v.get("icon") for v in views if isinstance(v.get("icon"), dict)]
    for icon in icons:
        path = icon.get("path")
        if isinstance(path, str) and os.path.isabs(path) and os.path.isfile(path):
            return path
    for icon in icons:
        name = icon.get("name")
        if isinstance(name, str) and name.strip():
            return name
    return ""


# App ids that name a runtime, not the app: every Wine or Proton game shares one.
GENERIC_APP_IDS = frozenset({"steam_proton", "wine", "wine64"})


def is_generic_app_id(app_id: object) -> bool:
    """Whether an app id says nothing about which app the window belongs to."""
    return isinstance(app_id, str) and app_id.strip().lower() in GENERIC_APP_IDS


def _match_keys(value: object) -> set[str]:
    # "exe" is what a ``game.exe`` id has in common with every other one.
    return key_variants(value) - {"exe"}


def find_desktop(records: list[dict], app_id: str, titles: list | tuple = ()) -> dict | None:
    """The desktop entry of an app, from ``{"id", "wm_class", "name", ...}`` records.

    Tries the desktop file id, then StartupWMClass, against the app id. For a
    generic app id (see GENERIC_APP_IDS) the window title is compared with the
    entry name instead, so a game run through Proton finds its own launcher.
    Other apps are never matched by title: a terminal titled "Firefox" is not
    Firefox.
    """
    keys = _match_keys(app_id)
    if keys:
        for field_name in ("id", "wm_class"):
            for record in records:
                if keys & _match_keys(record.get(field_name)):
                    return record
    if is_generic_app_id(app_id):
        wanted = {
            t.strip().casefold() for t in titles if isinstance(t, str) and t.strip()
        }
        for record in records:
            name = record.get("name")
            if isinstance(name, str) and name.strip().casefold() in wanted:
                return record
    return None
