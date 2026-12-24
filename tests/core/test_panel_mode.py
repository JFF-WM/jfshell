from src.core.panel_mode import (
    MODE_CLASSIC,
    MODE_SINGLE,
    SINGLE_DEFAULT_HEIGHT,
    get_panel_mode,
    is_single_mode,
    normalize_panel_mode,
    popover_placement,
    other_panel_mode,
    set_panel_mode,
    is_quiet_style,
    single_dock_icon_size,
    single_edge_strip_height,
    single_tray_metrics,
    single_panel_metrics,
)


class _Config:
    def __init__(self, values):
        self.values = values

    def get_root_setting(self, path, default=None):
        return self.values.get(tuple(path), default)


def _top(height):
    return _Config({("org.jfshell.panel", "top", "height"): height})


def test_height_comes_from_the_named_panel():
    assert single_panel_metrics(_top(28), 0, "top")["panel_height"] == 28


def test_default_height_is_used_when_the_panel_has_none():
    metrics = single_panel_metrics(_Config({}), 0, "top", default_height=32)
    assert metrics["panel_height"] == 32


def test_single_panel_default_height_is_unchanged():
    assert single_panel_metrics(_Config({}))["panel_height"] == SINGLE_DEFAULT_HEIGHT


def test_unparsable_height_falls_back_to_the_given_default():
    metrics = single_panel_metrics(_top("tall"), 0, "top", default_height=32)
    assert metrics["panel_height"] == 32


def test_a_shorter_panel_gives_a_shorter_button():
    short = single_panel_metrics(_top(26), 0, "top")
    tall = single_panel_metrics(_top(40), 0, "top")
    assert short["button_height"] < tall["button_height"]


class _Store:
    """Config handler that keeps what set_root_setting is given."""

    def __init__(self, mode=None, accepts=True):
        self.values = {} if mode is None else {("org.jfshell.panel", "mode"): mode}
        self.accepts = accepts
        self.writes = []

    def get_root_setting(self, path, default=None):
        return self.values.get(tuple(path), default)

    def set_root_setting(self, path, value):
        self.writes.append((list(path), value))
        if self.accepts:
            self.values[tuple(path)] = value
        return self.accepts


def test_unset_mode_is_single():
    assert get_panel_mode(_Store()) == MODE_SINGLE
    assert is_single_mode(_Store())


def test_stored_mode_is_read_case_insensitively():
    assert get_panel_mode(_Store(" Single ")) == MODE_SINGLE
    assert is_single_mode(_Store("single"))


def test_unknown_mode_falls_back_to_single():
    assert normalize_panel_mode("floating") == MODE_SINGLE
    assert normalize_panel_mode(None) == MODE_SINGLE
    assert normalize_panel_mode(" Classic ") == MODE_CLASSIC


def test_toggle_target_alternates_between_the_two_modes():
    assert other_panel_mode(MODE_CLASSIC) == MODE_SINGLE
    assert other_panel_mode(MODE_SINGLE) == MODE_CLASSIC
    assert other_panel_mode("floating") == MODE_CLASSIC


def test_changing_the_mode_stores_it():
    store = _Store()
    assert set_panel_mode(store, "classic") is True
    assert store.writes == [(["org.jfshell.panel", "mode"], MODE_CLASSIC)]
    assert get_panel_mode(store) == MODE_CLASSIC


def test_asking_for_the_active_mode_writes_nothing():
    store = _Store("single")
    assert set_panel_mode(store, "single") is False
    assert store.writes == []


def test_a_mode_that_could_not_be_stored_is_not_reported_as_changed():
    assert set_panel_mode(_Store(accepts=False), "classic") is False


def _single(height):
    return _Config({("org.jfshell.panel", "single", "height"): height})


def test_dock_button_is_as_tall_as_the_panel_buttons():
    metrics = single_panel_metrics(_single(40))
    config = _single(40)
    config.values[("org.jfshell.panel", "single", "style")] = "standard"
    icon = single_dock_icon_size(config, 2)
    # icon + padding and border on both sides
    assert icon + 2 * 2 + 2 == metrics["button_height"]


def test_dock_icon_grows_with_the_panel_height():
    assert single_dock_icon_size(_single(56), 2) > single_dock_icon_size(_single(40), 2)


def test_dock_icon_is_never_unusably_small():
    assert single_dock_icon_size(_single(10), 6) == 16


def test_tray_icons_are_capped_on_a_tall_panel():
    tall = single_panel_metrics(_top(80), 0, "top")
    tray = single_tray_metrics(tall)
    assert tray["icon_size"] <= 22
    assert tray["icon_size"] < tall["icon_size"]
    assert tray["button_height"] <= tall["button_height"]


def test_tray_icons_never_exceed_the_panel_icon():
    small = single_panel_metrics(_top(26), 0, "top")
    tray = single_tray_metrics(small)
    assert tray["icon_size"] <= small["icon_size"]


def test_edge_strip_fills_the_panel_below_its_border():
    assert single_edge_strip_height(_single(40)) == 39
    assert single_edge_strip_height(_single(56)) == 55


def test_edge_strip_is_never_zero():
    assert single_edge_strip_height(_single(1)) == 1


class _Styled:
    def __init__(self, mode, single):
        self.data = {"mode": mode, "single": single}

    def get_root_setting(self, path, default=None):
        node = self.data
        for key in path[1:]:
            if key not in node:
                return default
            node = node[key]
        return node


def test_quiet_is_the_look_of_the_single_panel_unless_told_otherwise():
    assert is_quiet_style(_Styled("single", {}))
    assert is_quiet_style(_Styled("single", {"style": "quiet"}))
    assert not is_quiet_style(_Styled("single", {"style": "standard"}))
    assert not is_quiet_style(_Styled("classic", {"style": "quiet"}))


def test_quiet_gives_the_dock_the_height_and_the_tray_weight():
    quiet = _Styled("single", {"height": 56})
    standard = _Styled("single", {"height": 56, "style": "standard"})
    # A panel of 50px holds the icons the standard look needs 55px for.
    assert single_dock_icon_size(quiet, 2) == single_dock_icon_size(standard, 2) + 4
    low = _Styled("single", {"height": 50})
    assert single_dock_icon_size(low, 2) == 39
    assert single_tray_metrics(single_panel_metrics(low), quiet=True)["icon_size"] == 21
    metrics = single_panel_metrics(quiet)
    assert (
        single_tray_metrics(metrics, quiet=True)["icon_size"]
        > single_tray_metrics(metrics)["icon_size"]
    )


def test_a_popover_sits_above_the_panel_wherever_it_opens_from():
    assert popover_placement((900, 0, 40), 500, 1920) == ("center", 0, -8)
    assert popover_placement((900, 9, 40), 500, 1920) == ("center", 0, -17)


def test_a_popover_keeps_off_the_sides_of_the_screen():
    # 8px from the right edge: the clock ends 12px before it
    assert popover_placement((1850, 5, 58), 560, 1920) == ("end", 4, -13)
    assert popover_placement((10, 5, 30), 560, 1920) == ("start", -2, -13)
