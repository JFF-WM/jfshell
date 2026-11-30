"""Tests: how long a notification stays open for its app (_activate.py helpers)."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

_PATH = (
    Path(__file__).resolve().parents[5]
    / "src"
    / "plugins"
    / "experimental"
    / "dbus"
    / "notification"
    / "_activate.py"
)
_NAME = "notification_lifetime_under_test"
_spec = importlib.util.spec_from_file_location(_NAME, _PATH)
act = importlib.util.module_from_spec(_spec)
sys.modules[_NAME] = act
_spec.loader.exec_module(act)


class Server:
    """What close_for_apps needs from the notification daemon."""

    def __init__(self, ids):
        self.notifications = {i: {} for i in ids}
        self.closed = []

    def emit_closed(self, nid, reason):
        self.notifications.pop(nid, None)
        self.closed.append((nid, reason))


class OldestOverLimitTest(unittest.TestCase):
    def test_under_the_limit_nothing_closes(self):
        self.assertEqual(act.oldest_over_limit({1: 0, 2: 0}, 2), [])
        self.assertEqual(act.oldest_over_limit({}, 2), [])

    def test_the_oldest_go_first(self):
        live = {i: 0 for i in (5, 6, 7, 8, 9)}  # insertion order is age
        self.assertEqual(act.oldest_over_limit(live, 3), [5, 6])

    def test_default_limit(self):
        live = {i: 0 for i in range(act.MAX_LIVE_NOTIFICATIONS + 2)}
        self.assertEqual(act.oldest_over_limit(live), [0, 1])


class CloseForAppsTest(unittest.TestCase):
    def test_reports_only_notifications_that_are_still_open(self):
        server = Server([1, 2, 3])
        done = act.close_for_apps(server, [2, 9, 3])
        self.assertEqual(done, [2, 3])
        self.assertEqual(server.closed, [(2, 2), (3, 2)])
        self.assertEqual(list(server.notifications), [1])

    def test_a_reason_can_be_given(self):
        server = Server([1])
        act.close_for_apps(server, [1], reason=1)
        self.assertEqual(server.closed, [(1, 1)])

    def test_asking_twice_reports_once(self):
        server = Server([1])
        act.close_for_apps(server, [1])
        self.assertEqual(act.close_for_apps(server, [1]), [])
        self.assertEqual(len(server.closed), 1)

    def test_a_generator_of_ids_works(self):
        server = Server([1, 2])
        self.assertEqual(act.close_for_apps(server, (i for i in (1, 2))), [1, 2])

    def test_no_server_or_a_server_without_the_methods_does_nothing(self):
        self.assertEqual(act.close_for_apps(None, [1]), [])
        self.assertEqual(act.close_for_apps(SimpleNamespace(), [1]), [])
        self.assertEqual(
            act.close_for_apps(SimpleNamespace(notifications={1: {}}), [1]), []
        )


if __name__ == "__main__":
    unittest.main()
