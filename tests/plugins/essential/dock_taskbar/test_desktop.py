"""Tests: find_desktop, matching a window to its desktop entry."""

import importlib.util
import sys
import unittest
from pathlib import Path

_MODEL = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "plugins"
    / "essential"
    / "dock_taskbar"
    / "_model.py"
)
_NAME = "dock_taskbar_model_desktop_under_test"
_spec = importlib.util.spec_from_file_location(_NAME, _MODEL)
model = importlib.util.module_from_spec(_spec)
sys.modules[_NAME] = model  # dataclasses look their module up here
_spec.loader.exec_module(model)

NINE_SOLS = {
    "id": "Ninesouls",
    "wm_class": "ninesols.exe",
    "name": "NineSols",
    "icon": "/home/neo/bottles/NineSols.png",
}
FIREFOX = {"id": "firefox", "wm_class": "firefox", "name": "Firefox", "icon": "firefox"}
NAUTILUS = {
    "id": "org.gnome.Nautilus",
    "wm_class": "",
    "name": "Files",
    "icon": "org.gnome.Nautilus",
}
OTHER_GAME = {"id": "other", "wm_class": "other.exe", "name": "Other", "icon": "x"}
RECORDS = [FIREFOX, NAUTILUS, NINE_SOLS, OTHER_GAME]


class FindDesktopTest(unittest.TestCase):
    def test_desktop_file_id(self):
        self.assertIs(model.find_desktop(RECORDS, "firefox"), FIREFOX)
        self.assertIs(model.find_desktop(RECORDS, "Firefox"), FIREFOX)

    def test_last_part_of_a_reverse_dns_id(self):
        self.assertIs(model.find_desktop(RECORDS, "nautilus"), NAUTILUS)

    def test_startup_wm_class(self):
        self.assertIs(model.find_desktop(RECORDS, "ninesols.exe"), NINE_SOLS)

    def test_exe_alone_never_matches(self):
        self.assertIsNone(model.find_desktop(RECORDS, "unknown.exe"))

    def test_generic_app_id_falls_back_to_the_title(self):
        found = model.find_desktop(RECORDS, "steam_proton", ["NineSols"])
        self.assertIs(found, NINE_SOLS)

    def test_title_is_compared_ignoring_case_and_spaces(self):
        found = model.find_desktop(RECORDS, "steam_proton", ["  ninesols "])
        self.assertIs(found, NINE_SOLS)

    def test_generic_app_id_without_a_matching_title(self):
        self.assertIsNone(model.find_desktop(RECORDS, "steam_proton", ["Hades"]))
        self.assertIsNone(model.find_desktop(RECORDS, "steam_proton", []))

    def test_other_apps_are_never_matched_by_title(self):
        self.assertIsNone(model.find_desktop(RECORDS, "kitty", ["NineSols"]))
        self.assertIsNone(model.find_desktop(RECORDS, "nil", ["Firefox"]))

    def test_id_match_comes_before_the_title(self):
        records = [{"id": "steam_proton", "wm_class": "", "name": "Proton", "icon": "p"}]
        records.append(NINE_SOLS)
        found = model.find_desktop(records, "steam_proton", ["NineSols"])
        self.assertIs(found, records[0])

    def test_empty_inputs(self):
        self.assertIsNone(model.find_desktop([], "firefox"))
        self.assertIsNone(model.find_desktop(RECORDS, ""))
        self.assertIsNone(model.find_desktop(RECORDS, "steam_proton", [None, 3]))

    def test_generic_app_ids(self):
        self.assertTrue(model.is_generic_app_id("steam_proton"))
        self.assertTrue(model.is_generic_app_id("Wine"))
        self.assertFalse(model.is_generic_app_id("firefox"))
        self.assertFalse(model.is_generic_app_id(None))


if __name__ == "__main__":
    unittest.main()
