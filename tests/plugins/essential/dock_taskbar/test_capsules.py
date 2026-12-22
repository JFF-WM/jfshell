"""Tests: the windows of a jff container as one entry of the dock (_model.py).

_model.py is loaded by file path because the plugin folder has no __init__.py.
"""

import importlib.util
import sys
from pathlib import Path

_MODEL = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "plugins"
    / "essential"
    / "dock_taskbar"
    / "_model.py"
)
_NAME = "dock_taskbar_model_capsules_under_test"
_spec = importlib.util.spec_from_file_location(_NAME, _MODEL)
model = importlib.util.module_from_spec(_spec)
sys.modules[_NAME] = model  # dataclasses look their module up here
_spec.loader.exec_module(model)


def win(wid, app="kitty", box=None, focused=False, x=0):
    return {
        "id": wid,
        "app_id": app,
        "container": None if box is None else {"id": box, "name": "Dev"},
        "is_focused": focused,
        "geometry": {"x": x, "y": 0, "width": 10, "height": 10},
    }


def build(views, pinned=(), order=(), **kw):
    boxes = model.group_boxes(views, **kw)
    return model.build_entries(list(pinned), views, list(order), boxes=boxes)


def ids(entry):
    return [v["id"] for v in entry.views]


def test_a_container_is_one_entry_and_its_windows_leave_the_app_icons():
    views = [win(1, box=0), win(2, "web", box=0), win(3)]
    entries, order = build(views)
    assert order == ["box:0", "app:kitty"]
    box, app = entries
    assert (box.kind, box.name, ids(box)) == (model.BOX, "Dev", [1, 2])
    assert [t.app_id for t in box.tabs] == ["kitty", "web"]
    assert ids(app) == [3]


def test_one_window_is_not_a_capsule():
    entries, _ = build([win(1, box=0)])
    assert [e.kind for e in entries] == [model.APP]


def test_a_launcher_knows_its_windows_are_in_a_container():
    pinned = [{"id": "web", "cmd": "web", "icon": "globe"}]
    entries, _ = build([win(1, "web", box=0), win(2, box=0)], pinned)
    launcher = entries[0]
    assert not launcher.running
    assert [v["id"] for v in launcher.contained] == [1]
    box = entries[-1]
    # The tab keeps the icon of the launcher.
    assert box.tabs[0].item["icon"] == "globe"
    assert box.tabs[1].item is None


def test_tabs_keep_their_place_on_a_workspace_that_is_not_shown():
    memory = {}
    views = [win(1, box=0), win(2, box=0, focused=True), win(3, box=0)]
    told = [{"id": 0, "windows": [3, 1, 2], "focused": 2}]
    box = model.group_boxes(views, told, memory)[0]
    assert (ids(box), box.front) == ([3, 1, 2], 2)
    # jff lists nothing now, and the stacking order changed.
    views = [win(2, box=0), win(4, box=0), win(3, box=0), win(1, box=0)]
    box = model.group_boxes(views, [], memory)[0]
    assert (ids(box), box.front) == ([3, 1, 2, 4], 2)
    model.group_boxes([win(9)], [], memory)
    assert memory == {}


def test_front_falls_back_when_its_window_closed():
    memory = {0: {"order": [1, 2, 3], "front": 1}}
    box = model.group_boxes([win(2, box=0), win(3, box=0)], [], memory)[0]
    assert box.front == 2
    assert box.front_view["id"] == 2


def test_capsule_stays_open_while_nothing_has_the_keyboard():
    views = [win(1, box=0), win(2)]
    assert model.opened_box(views, 0) == 0
    assert model.opened_box([win(1, box=0, focused=True)], None) == 0
    assert model.opened_box([win(1, box=0), win(2, focused=True)], 0) is None


def test_tabs_share_one_place_and_tiles_do_not():
    assert not model.box_is_tiled([win(1), win(2)])
    assert model.box_is_tiled([win(1), win(2, x=10)])


def test_grid_stops_growing():
    assert model.grid_cells(5) == (5, 0, 3)
    assert model.grid_cells(8) == (8, 0, 4)
    assert model.grid_cells(10) == (10, 0, 5)
    assert model.grid_cells(12) == (9, 3, 5)


def test_a_capsule_moves_but_is_never_pinned():
    views = [win(1, box=0), win(2, box=0), win(3, "web")]
    pinned = [{"id": "files", "cmd": "files"}]
    entries, order = build(views, pinned)
    assert model.apply_drop(pinned, order, entries, "box:0", "app:web", True) == (
        pinned,
        ["app:web", "box:0"],
    )
    result = model.apply_drop(
        pinned, order[::-1], entries, "box:0", "pin:0:files", False, lambda e: None
    )
    assert result == (pinned, ["box:0", "app:web"])


def test_sound_of_a_group():
    flags = {1: (False, True), 2: (True, False)}
    assert model.any_audio([win(1), win(2)], flags) == (True, False)
    assert model.any_audio([win(1)], flags) == (False, True)
    assert model.any_audio([win(3)], flags) == (False, False)


def test_where_a_window_can_go():
    views = [win(1), win(2, "web"), win(3, box=0), win(4, box=0), win(5, box=1)]
    containers, loose = model.container_choices(views, views[0])
    assert [(cid, name, len(group)) for cid, name, group in containers] == [
        (0, "Dev", 2),
        (1, "Dev", 1),
    ]
    assert [v["id"] for v in loose] == [2]
    # Not the one it is in.
    containers, _ = model.container_choices(views, views[2])
    assert [cid for cid, _, _ in containers] == [1]
