"""Tests: window_icon, the icon a window brought along (jff "icon" field)."""

import importlib.util
import sys
import tempfile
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
_NAME = "dock_taskbar_model_icon_under_test"
_spec = importlib.util.spec_from_file_location(_NAME, _MODEL)
model = importlib.util.module_from_spec(_spec)
sys.modules[_NAME] = model  # dataclasses look their module up here
_spec.loader.exec_module(model)


class WindowIconTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.png = str(Path(folder.name) / "icon.png")
        Path(self.png).write_bytes(b"png")
        self.missing = str(Path(folder.name) / "gone.png")

    def test_no_windows_or_no_icon(self):
        self.assertEqual(model.window_icon([]), "")
        self.assertEqual(model.window_icon([{"id": 1}, {"id": 2, "icon": None}]), "")

    def test_existing_file_is_used(self):
        views = [{"icon": {"name": None, "path": self.png}}]
        self.assertEqual(model.window_icon(views), self.png)

    def test_missing_file_is_skipped(self):
        views = [{"icon": {"name": None, "path": self.missing}}]
        self.assertEqual(model.window_icon(views), "")

    def test_relative_path_is_skipped(self):
        views = [{"icon": {"name": None, "path": "icon.png"}}]
        self.assertEqual(model.window_icon(views), "")

    def test_theme_name_is_used_without_a_file(self):
        views = [{"icon": {"name": "my-game", "path": None}}]
        self.assertEqual(model.window_icon(views), "my-game")

    def test_file_wins_over_a_name(self):
        views = [
            {"icon": {"name": "my-game", "path": None}},
            {"icon": {"name": None, "path": self.png}},
        ]
        self.assertEqual(model.window_icon(views), self.png)

    def test_first_window_with_an_icon_wins(self):
        views = [{"id": 1}, {"icon": {"name": "a", "path": None}}, {"icon": {"name": "b"}}]
        self.assertEqual(model.window_icon(views), "a")


if __name__ == "__main__":
    unittest.main()
