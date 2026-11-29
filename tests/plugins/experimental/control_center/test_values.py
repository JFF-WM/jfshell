"""Tests: the GTK-free helpers of the Control Center (_values.py)."""

import importlib.util
import sys
import unittest
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "plugins"
    / "experimental"
    / "control_center"
    / "_values.py"
)
_NAME = "control_center_values_under_test"
_spec = importlib.util.spec_from_file_location(_NAME, _PATH)
v = importlib.util.module_from_spec(_spec)
sys.modules[_NAME] = v
_spec.loader.exec_module(v)


class NamesTest(unittest.TestCase):
    def test_pretty(self):
        self.assertEqual(v.pretty("show_state_badges"), "Show state badges")
        self.assertEqual(v.pretty("top-panel"), "Top panel")
        self.assertEqual(v.pretty("OSD_size"), "OSD size")
        self.assertEqual(v.pretty(""), "")

    def test_category_title(self):
        self.assertEqual(v.category_title("theme"), "Appearance")
        self.assertEqual(v.category_title("dock_taskbar"), "Dock taskbar")

    def test_hint_keys(self):
        self.assertTrue(v.is_hint_key("size_hint"))
        self.assertTrue(v.is_hint_key("_section_hint"))
        self.assertTrue(v.is_hint_key("_items_hint"))
        self.assertFalse(v.is_hint_key("hinted"))


class KindTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(v.setting_kind("a", True), "switch")
        self.assertEqual(v.setting_kind("a", 3), "spin")
        self.assertEqual(v.setting_kind("a", 0.5), "spin")
        self.assertEqual(v.setting_kind("a", "x"), "entry")
        self.assertEqual(v.setting_kind("a", [1, 2]), "list")
        self.assertEqual(v.setting_kind("a", None), "label")

    def test_bool_is_not_taken_for_a_number(self):
        self.assertEqual(v.setting_kind("a", False), "switch")

    def test_container_keys_get_a_combo(self):
        for key in ("container", "Position", "target_container"):
            self.assertEqual(v.setting_kind(key, "top-panel"), "combo")

    def test_bool_like(self):
        self.assertIs(v.bool_like(1, True), True)
        self.assertIs(v.bool_like(0, False), False)
        self.assertEqual(v.bool_like(1, 5), 1)  # the default is not a boolean
        self.assertEqual(v.bool_like(7, True), 7)
        self.assertEqual(v.bool_like(1, None), 1)

    def test_combo_options_keep_an_unusual_value(self):
        self.assertEqual(v.combo_options("top-panel"), v.CONTAINER_OPTIONS)
        options = v.combo_options("my-custom-box")
        self.assertEqual(options[0], "my-custom-box")
        self.assertEqual(options[1:], v.CONTAINER_OPTIONS)
        self.assertEqual(v.combo_options(""), v.CONTAINER_OPTIONS)

    def test_list_kind(self):
        self.assertEqual(v.list_kind([1, 2]), "list:int")
        self.assertEqual(v.list_kind([1.5]), "list:float")
        self.assertEqual(v.list_kind(["a"]), "list:str")
        self.assertEqual(v.list_kind([]), "list:str")


class CastTextTest(unittest.TestCase):
    def test_text_stays_text(self):
        self.assertEqual(v.cast_text("007", "str"), "007")
        self.assertEqual(v.cast_text("true", "str"), "true")

    def test_lists(self):
        self.assertEqual(v.cast_text("1, 2,3", "list:int"), [1, 2, 3])
        self.assertEqual(v.cast_text("1.5, 2", "list:float"), [1.5, 2.0])
        self.assertEqual(v.cast_text("a, b ,, c", "list:str"), ["a", "b", "c"])
        self.assertEqual(v.cast_text("", "list:str"), [])

    def test_list_keeps_what_does_not_parse(self):
        self.assertEqual(v.cast_text("1, x", "list:int"), [1, "x"])

    def test_no_kind_is_guessed(self):
        self.assertEqual(v.cast_text("12"), 12)
        self.assertEqual(v.cast_text("1.5"), 1.5)
        self.assertIs(v.cast_text("True"), True)
        self.assertIs(v.cast_text("false"), False)
        self.assertEqual(v.cast_text("hello"), "hello")


class SearchTest(unittest.TestCase):
    DATA = {
        "show_audio_indicator": True,
        "show_audio_indicator_hint": "ignored text",
        "layout": {"spacing": 6},
        "apps": [{"name": "Terminal", "cmd": "kitty"}],
    }
    HINTS = {
        ("dock", "show_audio_indicator"): "Show a speaker on playing apps",
        ("dock", "layout"): "Sizes of the dock",
    }

    def blob(self):
        return v.build_search_blob(
            "Dock", self.DATA, lambda *keys: self.HINTS.get(keys, ""), ["dock"]
        )

    def test_blob_holds_names_hints_and_items(self):
        blob = self.blob()
        for word in ("dock", "show audio indicator", "speaker", "spacing", "terminal"):
            self.assertIn(word, blob)
        self.assertNotIn("ignored text", blob)

    def test_matches_needs_every_word(self):
        blob = self.blob()
        self.assertTrue(v.matches("audio speaker", blob))
        self.assertTrue(v.matches("  SPACING ", blob))
        self.assertFalse(v.matches("audio bluetooth", blob))

    def test_empty_query_matches_everything(self):
        self.assertTrue(v.matches("", "anything"))


if __name__ == "__main__":
    unittest.main()
