"""Tests: what a click on a notification does (_activate.py)."""

import logging
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from src.plugins.experimental.dbus.notification import _activate as act


def win(wid, app_id="firefox", title="", **extra):
    return {"id": wid, "app_id": app_id, "title": title, **extra}


class Plugin:
    """Just what activate_notification needs from a BasePlugin."""

    def __init__(self, windows):
        self.windows = windows
        self.focused = []
        self.opened = []
        self.scheduled = []
        self.ipc = SimpleNamespace(
            list_windows=lambda: [dict(w) for w in self.windows],
            set_focus=self.focused.append,
        )
        self.cmd = SimpleNamespace(open_url=self.opened.append, run=lambda c: None)
        self.compositor_helper = SimpleNamespace(move_cursor_middle=lambda wid: None)
        self.glib = SimpleNamespace(
            timeout_add=lambda ms, fn: self.scheduled.append((ms, fn))
        )
        self.logger = logging.getLogger("activate-test")

    def run_scheduled(self):
        for _ms, fn in self.scheduled:
            fn()
        self.scheduled.clear()


def notification(actions=("default", "Open"), **extra):
    return {
        "id": 7,
        "app_name": "Firefox",
        "summary": "someone",
        "body": "sent you a message",
        "actions": list(actions),
        "hints": {"desktop-entry": "firefox"},
        **extra,
    }


class ClickTest(unittest.TestCase):
    def click(self, plugin, notif):
        emitted = []
        result = act.activate_notification(
            plugin, notif, emit_action=lambda nid, key: emitted.append((nid, key))
        )
        return result, emitted

    def test_one_window_is_focused_at_once(self):
        plugin = Plugin([win(1)])
        result, emitted = self.click(plugin, notification())
        self.assertTrue(result)
        self.assertEqual(emitted, [(7, "default")])
        self.assertEqual(plugin.focused, [1])
        self.assertEqual(plugin.scheduled, [])

    def test_several_windows_wait_for_the_app_to_pick_one(self):
        plugin = Plugin([win(1, title="Docs"), win(2, title="Mail"), win(3, title="Feed")])
        result, emitted = self.click(plugin, notification())
        self.assertTrue(result)
        self.assertEqual(emitted, [(7, "default")])
        self.assertEqual(plugin.focused, [])  # not before the app had its say
        self.assertEqual(plugin.scheduled[0][0], act.REACT_DELAY_MS)

        # The app opened the tab in the third window: its title changes.
        plugin.windows[2]["title"] = "Instagram"
        plugin.run_scheduled()
        self.assertEqual(plugin.focused, [3])

    def test_an_urgent_window_is_the_one_the_app_picked(self):
        plugin = Plugin([win(1), win(2), win(3)])
        self.click(plugin, notification())
        plugin.windows[1]["urgent"] = True
        plugin.run_scheduled()
        self.assertEqual(plugin.focused, [2])

    def test_urgent_comes_before_a_changed_title(self):
        plugin = Plugin([win(1, title="a"), win(2, title="b"), win(3, title="c")])
        self.click(plugin, notification())
        plugin.windows[0]["title"] = "changed"
        plugin.windows[2]["urgent"] = True
        plugin.run_scheduled()
        self.assertEqual(plugin.focused, [3])

    def test_nothing_reacted_focuses_the_first_window(self):
        plugin = Plugin([win(1), win(2)])
        self.click(plugin, notification())
        plugin.run_scheduled()
        self.assertEqual(plugin.focused, [1])

    def test_without_a_default_action_the_first_window_is_focused_at_once(self):
        plugin = Plugin([win(1), win(2)])
        result, emitted = self.click(plugin, notification(actions=()))
        self.assertTrue(result)
        self.assertEqual(emitted, [])
        self.assertEqual(plugin.focused, [1])
        self.assertEqual(plugin.scheduled, [])

    def test_a_failing_timer_still_focuses_a_window(self):
        plugin = Plugin([win(1), win(2)])

        def broken(ms, fn):
            raise RuntimeError("no main loop")

        plugin.glib = SimpleNamespace(timeout_add=broken)
        self.click(plugin, notification())
        self.assertEqual(plugin.focused, [1])

    def test_an_explicit_link_is_opened_and_nothing_else_happens(self):
        plugin = Plugin([win(1), win(2)])
        notif = notification()
        notif["hints"]["url"] = "https://example.org/x"
        result, emitted = self.click(plugin, notif)
        self.assertTrue(result)
        self.assertEqual(plugin.opened, ["https://example.org/x"])
        self.assertEqual((emitted, plugin.focused), ([], []))

    def test_a_link_in_the_text_is_the_last_resort(self):
        plugin = Plugin([])
        notif = notification(actions=(), body="see https://example.org/page.")
        notif["hints"] = {}
        notif["app_name"] = ""
        result, _ = self.click(plugin, notif)
        self.assertTrue(result)
        self.assertEqual(plugin.opened, ["https://example.org/page"])

    def screenshot(self, folder, **extra):
        shot = Path(folder) / "Screenshot from 2026-12-22.png"
        shot.write_bytes(b"x")
        return str(shot), {
            "id": 7,
            "app_name": "jff",
            "summary": "Screenshot saved",
            "body": f"{shot}\nCopied to the clipboard.",
            "actions": "[]",
            "hints": {},
            **extra,
        }

    def test_a_screenshot_is_opened(self):
        with TemporaryDirectory() as folder:
            shot, notif = self.screenshot(folder)
            plugin = Plugin([win(1, "jff-settings")])
            self.assertTrue(self.click(plugin, notif)[0])
            self.assertEqual((plugin.opened, plugin.focused), ([shot], []))

    def test_an_app_that_takes_the_click_comes_before_the_file(self):
        with TemporaryDirectory() as folder:
            _, notif = self.screenshot(folder, actions=["default", "Open"])
            plugin = Plugin([])
            _, emitted = self.click(plugin, notif)
            self.assertEqual((plugin.opened, emitted), ([], [(7, "default")]))

    def test_the_picture_is_opened_when_there_is_no_window(self):
        with TemporaryDirectory() as folder:
            shot, notif = self.screenshot(folder, body="test")
            notif["hints"] = {"image-path": shot}
            plugin = Plugin([])
            self.click(plugin, notif)
            self.assertEqual(plugin.opened, [shot])
            # A chat with a picture of the sender still goes to its window.
            plugin = Plugin([win(1, "jff")])
            self.click(plugin, notif)
            self.assertEqual((plugin.opened, plugin.focused), ([], [1]))


class FindViewsTest(unittest.TestCase):
    def find(self, windows, candidates):
        return [v["id"] for v in act._find_views(Plugin(windows), candidates)]

    def test_exact_matches_come_before_loose_ones(self):
        windows = [win(1, "firefox-esr"), win(2, "firefox"), win(3, "Firefox")]
        self.assertEqual(self.find(windows, ["firefox"]), [2, 3])

    def test_loose_match_when_there_is_no_exact_one(self):
        windows = [win(1, "kitty"), win(2, "org.mozilla.firefox")]
        self.assertEqual(self.find(windows, ["firefox"]), [2])

    def test_short_candidates_never_match_loosely(self):
        self.assertEqual(self.find([win(1, "kitty")], ["ki"]), [])

    def test_nil_and_empty_app_ids_are_skipped(self):
        windows = [win(1, "nil"), win(2, ""), win(3, "firefox")]
        self.assertEqual(self.find(windows, ["nil", "firefox"]), [3])

    def test_a_later_exact_candidate_beats_an_earlier_loose_one(self):
        windows = [win(1, "firefox-esr"), win(2, "mozilla")]
        self.assertEqual(self.find(windows, ["firefox", "mozilla"]), [2])

    def test_find_view_gives_the_first(self):
        self.assertEqual(act._find_view(Plugin([win(4), win(5)]), ["firefox"])["id"], 4)
        self.assertIsNone(act._find_view(Plugin([]), ["firefox"]))

    def test_a_failing_ipc_finds_nothing(self):
        plugin = Plugin([win(1)])

        def broken():
            raise OSError("socket closed")

        plugin.ipc.list_windows = broken
        self.assertEqual(act._find_views(plugin, ["firefox"]), [])


if __name__ == "__main__":
    unittest.main()
