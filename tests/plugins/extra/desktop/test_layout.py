from src.plugins.extra.desktop._layout import (
    DesktopEntry,
    Grid,
    assign_cells,
    cell_at,
    cell_origin,
    cell_size,
    desktop_exposed,
    exposed_in_snapshot,
    first_free_cell,
    make_grid,
    natural_key,
    navigate,
    nearest_free_cell,
    normalize_rect,
    range_between,
    rubber_band_hits,
    sort_entries,
    split_rename,
    transfer_command,
    unique_name,
    validate_new_name,
    view_name_for_size,
    window_covers_desktop,
)

GRID = Grid(cell_w=100, cell_h=100, cols=5, rows=3, margin=10)


def _entry(name, kind="file", **kw):
    return DesktopEntry(key=f"k:{name}", name=name, kind=kind, **kw)


def test_natural_key_orders_numbers_by_value_and_ignores_case():
    names = ["file10", "File2", "file1"]
    assert sorted(names, key=natural_key) == ["file1", "File2", "file10"]


def test_sort_puts_system_icons_then_folders_then_files():
    entries = [
        _entry("b.txt"),
        _entry("Docs", "dir"),
        DesktopEntry(key="trash", name="Bin", kind="system", rank=1),
        DesktopEntry(key="home", name="Home", kind="system", rank=0),
        _entry("a.txt"),
    ]
    names = [e.name for e in sort_entries(entries, "name")]
    assert names == ["Home", "Bin", "Docs", "a.txt", "b.txt"]


def test_sort_by_size_modified_and_type():
    entries = [
        _entry("big.zip", size=900, mtime=1.0, extension=".zip"),
        _entry("small.txt", size=5, mtime=3.0, extension=".txt"),
    ]
    assert [e.name for e in sort_entries(entries, "size")] == ["small.txt", "big.zip"]
    assert [e.name for e in sort_entries(entries, "modified")] == ["small.txt", "big.zip"]
    assert [e.name for e in sort_entries(entries, "type")] == ["small.txt", "big.zip"]


def test_unknown_sort_key_sorts_by_name():
    entries = [_entry("b"), _entry("a")]
    assert [e.name for e in sort_entries(entries, "nonsense")] == ["a", "b"]


def test_view_name_picks_the_closest_preset():
    assert view_name_for_size(64) == "large"
    assert view_name_for_size(50) == "medium"
    assert view_name_for_size(20) == "small"


def test_grid_has_at_least_one_cell():
    grid = make_grid(10, 10, 48, 2, 8)
    assert (grid.cols, grid.rows) == (1, 1)
    width, height = cell_size(48, 2)
    big = make_grid(width * 4 + 16, height * 3 + 16, 48, 2, 8)
    assert (big.cols, big.rows) == (4, 3)


def test_cell_origin_and_cell_at_agree_and_clamp():
    assert cell_origin(GRID, (2, 1)) == (210, 110)
    assert cell_at(GRID, 215, 115) == (2, 1)
    assert cell_at(GRID, -50, -50) == (0, 0)
    assert cell_at(GRID, 5000, 5000) == (4, 2)


def test_first_free_cell_fills_columns_top_to_bottom_and_spills_right():
    taken = {(0, 0), (0, 1)}
    assert first_free_cell(GRID, taken) == (0, 2)
    taken |= {(0, 2)}
    assert first_free_cell(GRID, taken) == (1, 0)
    full = {(c, r) for c in range(5) for r in range(3)}
    assert first_free_cell(GRID, full) == (5, 0)


def test_nearest_free_cell_returns_target_when_free():
    assert nearest_free_cell(GRID, (2, 1), set()) == (2, 1)


def test_nearest_free_cell_skips_taken_cells():
    taken = {(2, 1)}
    cell = nearest_free_cell(GRID, (2, 1), taken)
    assert cell not in taken
    assert abs(cell[0] - 2) + abs(cell[1] - 1) == 1


def test_nearest_free_cell_stays_on_the_rows_of_the_grid():
    taken = {(0, 0), (0, 1), (0, 2)}
    cell = nearest_free_cell(GRID, (0, 1), taken)
    assert cell == (1, 1)
    assert 0 <= cell[1] < GRID.rows


def test_assign_cells_auto_arrange_ignores_saved_cells():
    cells, fresh = assign_cells(GRID, ["a", "b", "c", "d"], {"a": (4, 2)}, True)
    assert cells == {"a": (0, 0), "b": (0, 1), "c": (0, 2), "d": (1, 0)}
    assert fresh == set()


def test_assign_cells_keeps_saved_and_places_new_keys_in_free_cells():
    cells, fresh = assign_cells(GRID, ["a", "b"], {"a": (0, 0)}, False)
    assert cells["a"] == (0, 0)
    assert cells["b"] == (0, 1)
    assert fresh == {"b"}


def test_assign_cells_moves_a_clash_without_marking_it_fresh():
    cells, fresh = assign_cells(GRID, ["a", "b"], {"a": (1, 1), "b": (1, 1)}, False)
    assert cells["a"] == (1, 1)
    assert cells["b"] != (1, 1)
    assert fresh == set()


def test_assign_cells_moves_a_key_whose_row_left_the_grid_but_keeps_it_unfresh():
    cells, fresh = assign_cells(GRID, ["a"], {"a": (0, 9)}, False)
    assert cells["a"] == (0, 2)
    assert fresh == set()


def test_navigate_moves_along_the_arrow_and_prefers_the_same_line():
    cells = {"a": (0, 0), "b": (0, 1), "c": (1, 0), "d": (2, 2)}
    assert navigate(cells, "a", "down") == "b"
    assert navigate(cells, "a", "right") == "c"
    assert navigate(cells, "b", "up") == "a"
    assert navigate(cells, "a", "left") is None
    assert navigate(cells, "a", "sideways") is None
    assert navigate(cells, "missing", "down") is None


def test_range_between_works_in_both_directions():
    order = ["a", "b", "c", "d"]
    assert range_between(order, "b", "d") == ["b", "c", "d"]
    assert range_between(order, "d", "b") == ["b", "c", "d"]
    assert range_between(order, None, "c") == ["c"]
    assert range_between(order, "a", "zzz") == []


def test_rubber_band_hits_only_touching_rectangles():
    rects = {"in": (10, 10, 50, 50), "out": (200, 200, 50, 50)}
    assert rubber_band_hits(rects, normalize_rect(0, 0, 30, 30)) == ["in"]
    assert rubber_band_hits(rects, normalize_rect(30, 30, 0, 0)) == ["in"]
    assert rubber_band_hits(rects, normalize_rect(100, 100, 150, 150)) == []


def test_unique_name_numbers_a_taken_name():
    assert unique_name("New folder", []) == "New folder"
    assert unique_name("New folder", ["New folder"]) == "New folder (2)"
    taken = ["New Text Document.txt", "New Text Document (2).txt"]
    assert unique_name("New Text Document", taken, ".txt") == "New Text Document (3).txt"


def test_split_rename_keeps_extension_out_of_the_selection():
    assert split_rename("notes.txt", False) == ("notes", ".txt")
    assert split_rename("archive.tar.gz", False) == ("archive.tar", ".gz")
    assert split_rename(".bashrc", False) == (".bashrc", "")
    assert split_rename("My.Folder", True) == ("My.Folder", "")


def test_validate_new_name():
    assert validate_new_name("ok", "old", ["other"]) is None
    assert validate_new_name("old", "old", ["old"]) is None
    assert validate_new_name("  ", "old", []) is not None
    assert validate_new_name("a/b", "old", []) is not None
    assert validate_new_name("..", "old", []) is not None
    assert validate_new_name("other", "old", ["other"]) is not None


def test_transfer_command_copies_and_moves_with_numbered_backups():
    copy = transfer_command("copy", ["/tmp/a", "/tmp/b"], "/home/u/Desktop")
    assert copy[:2] == ["cp", "-r"]
    assert "--backup=numbered" in copy
    assert copy[-2:] == ["/tmp/a", "/tmp/b"]
    move = transfer_command("move", ["/tmp/a"], "/home/u/Desktop")
    assert move[0] == "mv" and "-r" not in move


def test_transfer_command_skips_sources_already_on_the_desktop():
    assert transfer_command("copy", ["/home/u/Desktop/a"], "/home/u/Desktop") == []
    mixed = transfer_command("copy", ["/home/u/Desktop/a", "/tmp/b"], "/home/u/Desktop")
    assert mixed[-1] == "/tmp/b" and "/home/u/Desktop/a" not in mixed


def _win(**kw):
    return {"id": 1, "workspace": 1, "output": "DP-1", **kw}


def test_desktop_is_exposed_with_no_windows():
    assert desktop_exposed(False, [], 1, "DP-1")


def test_overview_hides_the_desktop():
    assert not desktop_exposed(True, [], 1, "DP-1")
    assert not desktop_exposed(True, [_win(minimized=True)], 1, "DP-1")


def _snapshot(**kw):
    outputs = [{"name": "DP-1", "workspace": 1}, {"name": "HDMI-A-1", "workspace": 2}]
    return {"overview": False, "outputs": outputs, "windows": [], **kw}


def test_overview_hides_only_the_desktop_of_its_monitor():
    snap = _snapshot(overview=True, overview_output="HDMI-A-1", workspace=2)
    assert exposed_in_snapshot(snap, "DP-1")
    assert not exposed_in_snapshot(snap, "HDMI-A-1")
    assert not exposed_in_snapshot(snap, None)
    assert not exposed_in_snapshot({**snap, "overview_output": None}, "DP-1")


def test_the_workspace_is_the_one_of_the_desktops_monitor():
    snap = _snapshot(workspace=2, windows=[_win()])
    assert not exposed_in_snapshot(snap, "DP-1")
    assert exposed_in_snapshot(snap, "HDMI-A-1")


def test_window_on_the_current_workspace_covers_the_desktop():
    assert not desktop_exposed(False, [_win()], 1, "DP-1")


def test_show_desktop_all_windows_minimized():
    wins = [_win(minimized=True), _win(id=2, hidden=True)]
    assert desktop_exposed(False, wins, 1, "DP-1")


def test_one_visible_window_among_minimized_ones_still_covers():
    wins = [_win(minimized=True), _win(id=2)]
    assert not desktop_exposed(False, wins, 1, "DP-1")


def test_window_on_another_workspace_does_not_cover():
    assert desktop_exposed(False, [_win(workspace=2)], 1, "DP-1")


def test_sticky_window_covers_every_workspace():
    assert not desktop_exposed(False, [_win(workspace=2, sticky=True)], 1, "DP-1")


def test_window_on_another_monitor_does_not_cover():
    assert desktop_exposed(False, [_win(output="HDMI-A-1")], 1, "DP-1")


def test_unknown_workspace_or_output_filters_nothing():
    assert not desktop_exposed(False, [_win(workspace=2)], None, "DP-1")
    assert not desktop_exposed(False, [_win(output="HDMI-A-1")], 1, None)


def test_junk_entries_are_ignored():
    assert desktop_exposed(False, [None, "x"], 1, "DP-1")
    assert not window_covers_desktop(None, 1, "DP-1")
