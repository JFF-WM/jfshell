from src.shared.renamed_plugins import apply_renames

OLD = "org.jfshell.plugin.focused_app_icon"
NEW = "org.jfshell.plugin.window_title"


def test_settings_and_state_move_to_the_new_name():
    config = {
        OLD: {"max_name_chars": 30},
        "plugins": {"disabled": ["weather", "focused_app_icon"]},
    }
    assert apply_renames(config)
    assert config == {
        NEW: {"max_name_chars": 30},
        "plugins": {"disabled": ["weather", "window_title"]},
    }
    assert not apply_renames(config)


def test_the_new_section_wins():
    config = {OLD: {"max_name_chars": 30}, NEW: {"max_name_chars": 50}}
    assert apply_renames(config)
    assert config == {NEW: {"max_name_chars": 50}}


def test_other_configs_are_left_alone():
    assert not apply_renames({})
    assert not apply_renames({"plugins": {"disabled": ["weather"]}})
