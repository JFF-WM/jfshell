import importlib
import logging
import sys
import types
import unittest
from types import SimpleNamespace

from src.plugins.experimental.global_menu._menu_model import MenuEntry

_PKG = "src.plugins.experimental.global_menu"
_TOUCHED = (
    "src.plugins.core._base",
    _PKG + "._adaptive",
    _PKG + "._dbus",
    _PKG + "._gmenu",
    _PKG + ".global_menu",
)
_saved: dict = {}


class _Button:
    """Records what the panel's fit pass would look at."""

    def __init__(self, label=""):
        self.label = label
        self.classes = []
        self.valign = None
        self.sensitive = True

    def add_css_class(self, name):
        self.classes.append(name)

    def set_valign(self, value):
        self.valign = value

    def set_sensitive(self, value):
        self.sensitive = value

    def connect(self, *args):
        pass


class _Box:
    def __init__(self):
        self.children = []

    def append(self, child):
        self.children.append(child)

    def remove(self, child):
        self.children.remove(child)


def _install_stubs():
    class BasePlugin:
        def __init__(self, panel_instance):
            self.logger = logging.getLogger("global-menu-test")

        def get_plugin_setting_add_hint(self, path, default, hint):
            return default

    base = types.ModuleType("src.plugins.core._base")
    base.BasePlugin = BasePlugin
    sys.modules[base.__name__] = base
    for name, attrs in (
        ("_adaptive", {"AdaptiveMenuBar": object}),
        ("_dbus", {"DBusMenuClient": object, "connect_session_bus": None}),
        ("_gmenu", {"GMenuClient": object}),
    ):
        module = types.ModuleType(f"{_PKG}.{name}")
        for key, value in attrs.items():
            setattr(module, key, value)
        sys.modules[module.__name__] = module
    return importlib.import_module(_PKG + ".global_menu")


def setUpModule():
    global _module
    for name in _TOUCHED:
        if name in sys.modules:
            _saved[name] = sys.modules.pop(name)
    _module = _install_stubs()


def tearDownModule():
    for name in _TOUCHED:
        sys.modules.pop(name, None)
    sys.modules.update(_saved)


class FillBarFitTests(unittest.TestCase):
    """New buttons must be fitted when they are made, not at the panel's next tick.

    The top panel only adds ``panel-fit-keep`` on a 1 s timer, so for up to a second a
    freshly focused window's menu buttons kept their theme height, stretched the
    panel row and pushed the centered clock down before it snapped back.
    """

    def setUp(self):
        self.plugin = _module.get_plugin_class()(SimpleNamespace())
        self.plugin.gtk = SimpleNamespace(
            Button=_Button, Align=SimpleNamespace(CENTER="center")
        )
        self.plugin.gtk_helper = SimpleNamespace(add_cursor_effect=lambda w: None)
        self.plugin._box = _Box()
        self.plugin._bar = SimpleNamespace(set_visible=lambda visible: None)

    def test_new_buttons_are_fitted_immediately(self):
        entries = [
            MenuEntry(1, "File"),
            MenuEntry(2, "", separator=True),
            MenuEntry(3, "Edit"),
        ]
        self.plugin._fill_bar(0, entries)
        self.assertEqual([b.label for b in self.plugin._buttons], ["File", "Edit"])
        for button in self.plugin._buttons:
            self.assertIn("panel-fit-keep", button.classes)
            self.assertEqual(button.valign, "center")

    def test_buttons_keep_their_menu_classes(self):
        self.plugin._fill_bar(0, [MenuEntry(1, "File")])
        classes = self.plugin._buttons[0].classes
        self.assertIn("global-menu-button", classes)
        self.assertIn("flat", classes)


if __name__ == "__main__":
    unittest.main()
