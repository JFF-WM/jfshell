"""Tests: the Control Center window, built on a fake GTK/Adw (no display needed).

The fake keeps what the code puts into widgets (text, values, children,
signal handlers) so the tests can edit a row the way a user would and read
back what gets saved. It cannot say whether a real GTK call is valid; that
needs the real thing.
"""

import importlib
import importlib.util
import logging
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_DIR = (
    Path(__file__).resolve().parents[4] / "src" / "plugins" / "experimental" / "control_center"
)
_PKG = "src.plugins.experimental.control_center"
_TOUCHED = (
    "gi",
    "gi.repository",
    "src",
    "src.plugins",
    "src.plugins.core",
    "src.plugins.core._base",
    "src.plugins.experimental",
    _PKG,
    _PKG + "._values",
    _PKG + "._icons",
    _PKG + "._schemas",
    _PKG + "._helpers",
    _PKG + "._ui",
    _PKG + "._logic",
    _PKG + ".control_center",
)


# --------------------------------------------------------------------- fake GTK


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        # Gtk.Label.new(...), Gtk.Image.new_from_icon_name(...), enum members...
        return lambda *a, **k: cls(*a, **k)


class Fake(metaclass=_Meta):
    def __init__(self, *args, **kwargs):
        self.calls = []
        self.args = args
        self.props = dict(kwargs)
        self.children = []
        self.handlers = {}
        self.text = kwargs.get("text", "")
        self.title = kwargs.get("title")
        self.subtitle = kwargs.get("subtitle")
        self.active = False
        self.value = 0.0
        self.selected = 0
        self.model = None
        self.revealed = None
        self.visible_child = None
        self.selected_row = None
        self.extra = None
        self.responses = []
        self.presented = False

    # Python attributes the code puts on widgets: unset ones raise, as in PyGObject.
    _PLAIN = ("value_kind", "ui_key", "stack_name", "destroyed", "filter_func")

    def __getattr__(self, name):
        if name.startswith("__") or name in self._PLAIN:
            raise AttributeError(name)

        def method(*a, **k):
            self.calls.append((name, a, k))

        return method

    # signals
    def connect(self, signal, callback, *extra):
        self.handlers.setdefault(signal, []).append((callback, extra))
        return len(self.handlers[signal])

    def emit(self, signal, *args):
        for callback, extra in list(self.handlers.get(signal, [])):
            callback(self, *args, *extra)

    # text
    def set_text(self, text):
        self.text = text
        self.emit("changed")

    def get_text(self):
        return self.text

    def set_title(self, title):
        self.title = title

    def get_title(self):
        return self.title

    def set_subtitle(self, subtitle):
        self.subtitle = subtitle

    # values
    def set_active(self, active):
        changed = active != self.active
        self.active = active
        if changed:
            self.emit("notify::active", None)

    def get_active(self):
        return self.active

    def set_value(self, value):
        self.value = float(value)
        self.emit("notify::value", None)

    def get_value(self):
        return self.value

    def set_selected(self, index):
        changed = index != self.selected
        self.selected = index
        if changed:
            self.emit("notify::selected", None)

    def get_selected(self):
        return self.selected

    def set_model(self, model):
        self.model = model

    def get_selected_item(self):
        if self.model is None or not self.model.items:
            return None
        return SimpleNamespace(get_string=lambda: self.model.items[self.selected])

    def set_revealed(self, revealed):
        self.revealed = revealed

    # containers
    def _add(self, child, *rest):
        self.children.append(child)

    add = append = prepend = add_row = add_prefix = add_suffix = _add
    set_child = set_content = set_sidebar = add_top_bar = _add

    def add_named(self, child, name):
        child.stack_name = name
        self.children.append(child)

    def remove(self, child):
        if child in self.children:
            self.children.remove(child)

    def get_first_child(self):
        return self.children[0] if self.children else None

    def get_row_at_index(self, index):
        return self.children[index] if 0 <= index < len(self.children) else None

    def select_row(self, row):
        self.selected_row = row
        self.emit("row-selected", row)

    def set_visible_child_name(self, name):
        self.visible_child = name

    def get_visible_child_name(self):
        return self.visible_child

    def set_filter_func(self, func):
        self.filter_func = func

    def set_extra_child(self, widget):
        self.extra = widget

    def add_response(self, response_id, label):
        self.responses.append(response_id)

    def present(self, *args):
        self.presented = True

    def destroy(self):
        self.destroyed = True


class StringList(Fake):
    def __init__(self, items=(), *rest, **kwargs):
        super().__init__(**kwargs)
        self.items = list(items)


class Adjustment(Fake):
    pass


class SpinRow(Fake):
    def __init__(self, adjustment=None, *rest, **kwargs):
        super().__init__(**kwargs)
        if isinstance(adjustment, Adjustment):
            self.value = float(adjustment.args[0])


class AlertDialog(Fake):
    instances = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        AlertDialog.instances.append(self)


class _Namespace:
    def __init__(self, **classes):
        self._classes = dict(classes)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name not in self._classes:
            self._classes[name] = _Meta(name, (Fake,), {})
        return self._classes[name]


def _install_fakes():
    repository = types.ModuleType("gi.repository")
    namespace = {
        "Gtk": _Namespace(StringList=StringList, Adjustment=Adjustment),
        "Adw": _Namespace(SpinRow=SpinRow, AlertDialog=AlertDialog),
        "Gdk": _Namespace(),
        "GObject": _Namespace(),
        "Pango": _Namespace(),
    }
    for name, value in namespace.items():
        setattr(repository, name, value)
    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    gi.repository = repository
    sys.modules["gi"] = gi
    sys.modules["gi.repository"] = repository

    class BasePlugin:
        def __init__(self, panel_instance):
            self._panel_instance = panel_instance
            self.logger = logging.getLogger("control-center-test")
            self.plugins = {}
            self.glib = SimpleNamespace(timeout_add=lambda *a: None, timeout_add_seconds=lambda *a: None)
            self._gtk_helper = SimpleNamespace(icon_exist=lambda name: "")
            self.plugin_loader = SimpleNamespace(
                reload_plugin=lambda name: RELOADED.append(name),
                disable_plugin=lambda name: DISABLED.append(name),
            )

    for name in ("src", "src.plugins", "src.plugins.core", "src.plugins.experimental"):
        module = types.ModuleType(name)
        module.__path__ = []
        sys.modules[name] = module
    base = types.ModuleType("src.plugins.core._base")
    base.BasePlugin = BasePlugin
    sys.modules["src.plugins.core._base"] = base
    package = types.ModuleType(_PKG)
    package.__path__ = [str(_DIR)]
    sys.modules[_PKG] = package
    return importlib.import_module(_PKG + ".control_center")


RELOADED: list = []
DISABLED: list = []
_saved: dict = {}
_module = None


def setUpModule():
    global _module
    for name in _TOUCHED:
        if name in sys.modules:
            _saved[name] = sys.modules.pop(name)
    _module = _install_fakes()
    helpers = importlib.import_module(_PKG + "._helpers")
    # No shelling out to gsettings.
    helpers.ControlCenterHelpers._get_current_gsettings_theme = lambda self, s, k: ""


def tearDownModule():
    for name in _TOUCHED:
        sys.modules.pop(name, None)
    sys.modules.update(_saved)


# ------------------------------------------------------------------ test fixtures

DOCK = "org.jfshell.plugin.dock_taskbar"
CLOCK = "org.jfshell.plugin.clock"


def make_config():
    return {
        "org.jfshell.panel": {"theme": {"default": "dark"}},
        CLOCK: {"format": "%H:%M"},
        DOCK: {
            "show_audio_indicator": True,
            "legacy_flag": 1,
            "spacing": 6,
            "ratio": 0.5,
            "code": "007",
            "sizes": [1, 2],
            "position": "bottom-panel",
            "layout": {"icon_size": 40, "flags": {"deep": True}},
            "launchers": [{"name": "Terminal", "cmd": "kitty"}],
        },
    }


def make_default_config():
    return {
        DOCK: {
            "show_audio_indicator": True,
            "show_audio_indicator_hint": "Show a speaker on playing apps",
            "legacy_flag": True,
            "layout": {"_section_hint": "Sizes of the dock"},
        },
    }


class ConfigHandler:
    def __init__(self, config):
        self.config_data = config
        self.saves = 0
        self.removed = []
        self.updated = []
        self.fail_save = False

    def get_root_setting(self, path, default=None):
        node = self.config_data
        try:
            for key in path:
                node = node[key]
        except (KeyError, TypeError):
            return default
        return node

    def update_config(self, path, value):
        self.updated.append((path, value))

    def remove_root_setting(self, key):
        self.removed.append(key)
        self.config_data.pop(key, None)

    def save_config(self):
        if self.fail_save:
            raise OSError("disk full")
        self.saves += 1


class WindowTest(unittest.TestCase):
    def setUp(self):
        RELOADED.clear()
        DISABLED.clear()
        AlertDialog.instances.clear()
        self.handler = ConfigHandler(make_config())
        self.plugin = _module.get_plugin_class()(SimpleNamespace())
        self.plugin.config_handler = self.handler
        self.plugin.default_config = make_default_config()
        self.schemas = {}
        self.plugin.load_schemas = lambda: self.schemas
        self.plugin._initialize()
        self.plugin.do_activate()
        self.p = self.plugin

    def dock(self):
        return self.handler.config_data[DOCK]

    def widgets(self):
        return self.p.widget_map["dock_taskbar"]

    # --- structure

    def test_sidebar_has_appearance_first_then_the_plugins(self):
        self.assertEqual(
            list(self.p.category_rows),
            ["theme", "org.jfshell.panel", "clock", "dock_taskbar"],
        )
        self.assertEqual(self.p.ui_key_to_plugin_id_map["clock"], CLOCK)
        keys = [row.ui_key for row in self.p.sidebar_list.children]
        self.assertEqual(keys, list(self.p.category_rows))

    def test_there_is_a_page_for_every_category_and_the_first_is_open(self):
        names = [page.stack_name for page in self.p.content_stack.children]
        self.assertEqual(names, list(self.p.category_rows))
        self.assertEqual(self.p.content_stack.visible_child, "theme")
        self.assertEqual(self.p.content_title.title, "Appearance")

    def test_picking_a_category_opens_its_page(self):
        self.p.sidebar_list.select_row(self.p.category_rows["dock_taskbar"])
        self.assertEqual(self.p.content_stack.visible_child, "dock_taskbar")
        self.assertEqual(self.p.content_title.title, "Dock taskbar")
        self.assertEqual(self.p.content_page.title, "Dock taskbar")
        self.assertIn(("set_show_content", (True,), {}), self.p.split_view.calls)

    def test_settings_get_the_right_controls(self):
        w = self.widgets()
        names = lambda key: type(w[key]).__name__
        self.assertEqual(names("show_audio_indicator"), "SwitchRow")
        self.assertEqual(names("legacy_flag"), "SwitchRow")
        self.assertEqual(names("spacing"), "SpinRow")
        self.assertEqual(names("ratio"), "SpinRow")
        self.assertEqual(names("code"), "EntryRow")
        self.assertEqual(names("sizes"), "EntryRow")
        self.assertEqual(names("position"), "ComboRow")
        self.assertEqual(type(w["layout"]["icon_size"]).__name__, "SpinRow")
        self.assertEqual(type(w["layout"]["flags"]["deep"]).__name__, "SwitchRow")

    def test_a_zero_or_one_the_default_calls_a_boolean_is_a_switch(self):
        self.assertTrue(self.widgets()["legacy_flag"].active)

    # --- editing and saving

    def test_editing_marks_the_page_and_shows_the_banner(self):
        self.assertEqual(self.p.dirty, set())
        self.widgets()["show_audio_indicator"].set_active(False)
        self.assertEqual(self.p.dirty, {"dock_taskbar"})
        self.assertTrue(self.p.banner.revealed)

    def test_the_banner_button_saves(self):
        self.widgets()["spacing"].set_value(9)
        self.p.banner.emit("button-clicked")
        self.assertEqual(self.dock()["spacing"], 9)
        self.assertEqual(self.handler.saves, 1)
        self.assertEqual(self.p.dirty, set())
        self.assertFalse(self.p.banner.revealed)

    def test_saved_values_keep_their_types(self):
        w = self.widgets()
        w["show_audio_indicator"].set_active(False)
        w["spacing"].set_value(8)
        w["ratio"].set_value(0.75)
        w["code"].set_text("008")
        w["sizes"].set_text("3, 4, 5")
        w["position"].set_selected(0)
        w["layout"]["icon_size"].set_value(48)
        w["layout"]["flags"]["deep"].set_active(False)
        w["launchers"][0]["name_entry"].set_text("Shell")
        w["launchers"][0]["cmd_entry"].set_text("foot")
        self.p.save_dirty()

        dock = self.dock()
        self.assertIs(dock["show_audio_indicator"], False)
        self.assertEqual(dock["spacing"], 8)
        self.assertIsInstance(dock["spacing"], int)
        self.assertEqual(dock["ratio"], 0.75)
        self.assertEqual(dock["code"], "008")
        self.assertIsInstance(dock["code"], str)
        self.assertEqual(dock["sizes"], [3, 4, 5])
        self.assertEqual(dock["position"], "top-panel")
        self.assertEqual(dock["layout"]["icon_size"], 48)
        self.assertIs(dock["layout"]["flags"]["deep"], False)
        self.assertEqual(dock["launchers"], [{"name": "Shell", "cmd": "foot"}])
        self.assertEqual(self.handler.saves, 1)

    def test_saving_untouched_values_changes_nothing(self):
        before = make_config()[DOCK]
        self.p.mark_dirty("dock_taskbar")
        self.p.save_dirty()
        after = self.dock()
        self.assertEqual(after["code"], "007")  # text that looks like a number stays text
        self.assertEqual(after["ratio"], 0.5)
        self.assertEqual(after["position"], "bottom-panel")
        self.assertEqual(after["sizes"], [1, 2])
        self.assertEqual(after["launchers"], before["launchers"])
        self.assertEqual(after["layout"], before["layout"])

    def test_an_unusual_place_is_kept(self):
        self.handler.config_data[DOCK]["position"] = "my-own-box"
        self.p.logic.setup_categories()
        combo = self.widgets()["position"]
        self.assertEqual(combo.model.items[0], "my-own-box")
        self.p.mark_dirty("dock_taskbar")
        self.p.save_dirty()
        self.assertEqual(self.dock()["position"], "my-own-box")

    def test_a_failed_save_keeps_the_edits_pending(self):
        self.handler.fail_save = True
        self.widgets()["spacing"].set_value(9)
        self.p.save_dirty()
        self.assertEqual(self.p.dirty, {"dock_taskbar"})
        self.assertTrue(self.p.banner.revealed)

    def test_saving_with_nothing_edited_does_nothing(self):
        self.p.save_dirty()
        self.assertEqual(self.handler.saves, 0)

    # --- custom fields

    def _add_field(self, path, key, value):
        group = self.p.logic._create_custom_fields_group("dock_taskbar")
        self.p._on_add_field_clicked(None, group, "dock_taskbar")
        dialog = AlertDialog.instances[-1]
        path_row, key_row, value_row = dialog.extra.children
        path_row.text, key_row.text, value_row.text = path, key, value
        dialog.emit("response", "add")
        return group

    def test_adding_a_custom_field(self):
        group = self._add_field("extra", "answer", "42")
        self.assertEqual(self.p.dirty, {"dock_taskbar"})
        self.assertEqual(group.children[-1].title, "extra.answer")
        self.p.save_dirty()
        self.assertEqual(self.dock()["extra"]["answer"], 42)

    def test_a_custom_field_without_a_path_goes_at_the_top(self):
        self._add_field("", "mode", "fast")
        self.p.save_dirty()
        self.assertEqual(self.dock()["mode"], "fast")

    def test_a_custom_field_needs_a_name(self):
        group = self._add_field("extra", "  ", "1")
        self.assertEqual(self.p.dirty, set())
        self.assertEqual(len(group.children), 1)  # only the "add" row

    def test_a_custom_field_can_be_removed_before_saving(self):
        group = self._add_field("", "temp", "1")
        row = group.children[-1]
        remove_button = row.children[0]
        remove_button.emit("clicked")
        self.assertNotIn(row, group.children)
        self.p.save_dirty()
        self.assertNotIn("temp", self.dock())

    def test_cancelling_the_dialog_adds_nothing(self):
        group = self.p.logic._create_custom_fields_group("dock_taskbar")
        self.p._on_add_field_clicked(None, group, "dock_taskbar")
        AlertDialog.instances[-1].emit("response", "cancel")
        self.assertEqual(self.p.dirty, set())
        self.assertEqual(len(group.children), 1)

    # --- search

    def _visible(self, query):
        self.p.search_entry.text = query
        return [
            key
            for key, row in self.p.category_rows.items()
            if self.p.ui._row_filter(row)
        ]

    def test_search_matches_names_and_hints(self):
        self.assertEqual(self._visible(""), list(self.p.category_rows))
        self.assertEqual(self._visible("speaker"), ["dock_taskbar"])
        self.assertEqual(self._visible("format"), ["clock"])
        self.assertEqual(self._visible("gtk icon"), ["theme"])
        self.assertEqual(self._visible("nothing like this"), [])

    # --- closing

    def test_closing_without_edits_closes_at_once(self):
        win = self.p.win
        self.assertTrue(self.p.on_close_request(win))
        self.assertIsNone(self.p.win)
        self.assertEqual(AlertDialog.instances, [])

    def test_closing_with_edits_asks_first(self):
        win = self.p.win
        self.widgets()["spacing"].set_value(9)
        self.assertTrue(self.p.on_close_request(win))
        dialog = AlertDialog.instances[-1]
        self.assertEqual(dialog.responses, ["cancel", "discard", "save"])
        self.assertIs(self.p.win, win)

        dialog.emit("response", "cancel")
        self.assertIs(self.p.win, win)

        dialog.emit("response", "save")
        self.assertEqual(self.dock()["spacing"], 9)
        self.assertIsNone(self.p.win)

    def test_discarding_closes_without_saving(self):
        win = self.p.win
        self.widgets()["spacing"].set_value(9)
        self.p.on_close_request(win)
        AlertDialog.instances[-1].emit("response", "discard")
        self.assertIsNone(self.p.win)
        self.assertEqual(self.dock()["spacing"], 6)
        self.assertEqual(self.handler.saves, 0)

    def test_a_failed_save_keeps_the_window_open(self):
        win = self.p.win
        self.handler.fail_save = True
        self.widgets()["spacing"].set_value(9)
        self.p.on_close_request(win)
        AlertDialog.instances[-1].emit("response", "save")
        self.assertIs(self.p.win, win)

    # --- settings declared in .kdl files

    def _declare(self):
        def setting(type_, default=None, hint="", min=None, max=None, options=None):
            return SimpleNamespace(
                type=type_,
                default=default,
                hint=hint,
                min=min,
                max=max,
                options=options,
                accepts=lambda value: not (type_ == "int" and isinstance(value, str)),
            )

        self.schemas["org.jfshell.plugin.notes"] = SimpleNamespace(
            description="Notes",
            groups={},
            settings={
                ("width",): setting("int", 980, "Width of the dialog", min=400),
                ("panel", "title"): setting("string", "Notes"),
                ("latitude",): setting("float"),
            },
        )
        self.p.logic.setup_categories()
        return self.p.widget_map["notes"]

    def test_a_declared_plugin_is_listed_with_its_defaults(self):
        w = self._declare()
        self.assertIn("notes", self.p.category_rows)
        self.assertEqual(w["width"].value, 980)
        self.assertEqual(w["panel"]["title"].text, "Notes")
        self.assertEqual(w["latitude"].text, "")
        self.assertEqual(self._visible("width of the dialog"), ["notes"])

    def _panel(self):
        path = _DIR.parents[2] / "panel.kdl"
        spec = importlib.util.spec_from_file_location(
            "panel_schema", _DIR.parents[2] / "shared" / "plugin_schema.py"
        )
        kdl = importlib.util.spec_from_file_location(
            "src.shared.kdl_config", _DIR.parents[2] / "shared" / "kdl_config.py"
        )
        shared = types.ModuleType("src.shared")
        shared.kdl_config = importlib.util.module_from_spec(kdl)
        kdl.loader.exec_module(shared.kdl_config)
        with mock.patch.dict(sys.modules, {"src.shared": shared}):
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        self.schemas["org.jfshell.panel"] = module.load_schema(path)
        self.p.logic.setup_categories()
        return self.p.widget_map["org.jfshell.panel"]

    def test_the_panel_has_a_page_of_its_own(self):
        w = self._panel()
        self.p.logic.show_category("org.jfshell.panel")
        self.assertEqual(self.p.content_title.title, "Panel")
        self.assertEqual(list(self.p.category_rows)[:2], ["theme", "org.jfshell.panel"])
        self.assertEqual(w["single"]["height"].value, 40)
        self.assertEqual(w["mode"].model.items, ["single", "classic"])
        self.assertNotIn("theme", w)
        titles = [r.title for g in self._page("org.jfshell.panel").children for r in g.children]
        self.assertNotIn("Enabled", titles[:1])
        self.assertNotIn("Reset Settings", titles)

    def test_saving_the_panel_offers_a_restart(self):
        w = self._panel()
        restarts = []
        self.p._panel_instance.restart_shell = lambda: restarts.append(1)
        w["single"]["height"].set_value(52)
        self.p.save_dirty()
        self.assertEqual(
            self.handler.config_data["org.jfshell.panel"],
            {"theme": {"default": "dark"}, "single": {"height": 52}},
        )
        toast = [c for c in self.p.toast_overlay.calls if c[0] == "add_toast"][-1][1][0]
        self.assertEqual(restarts, [])
        toast.emit("button-clicked")
        self.assertEqual(restarts, [1])

    def test_saving_adds_only_the_changed_settings(self):
        w = self._declare()
        self.p.mark_dirty("notes")
        self.p.save_dirty()
        self.assertNotIn("org.jfshell.plugin.notes", self.handler.config_data)

        w["panel"]["title"].set_text("Memos")
        w["latitude"].set_text("-23.5")
        self.p.save_dirty()
        self.assertEqual(
            self.handler.config_data["org.jfshell.plugin.notes"],
            {"panel": {"title": "Memos"}, "latitude": -23.5},
        )

    def test_every_icon_the_window_asks_for_is_bundled(self):
        icons = sys.modules[_PKG + "._icons"]
        names = {icons.themed(i) for i in (*icons._CATEGORIES.values(), *icons._WORDS.values())}
        names.add(icons.for_category("something_new"))
        for path in _DIR.glob("*.py"):
            names |= set(re.findall(r'"(tabler-[\w-]+-symbolic)"', path.read_text()))
        missing = [n for n in names if not (icons.DIRECTORY / "hicolor/scalable/actions" / f"{n}.svg").is_file()]
        self.assertEqual(missing, [])

    # --- plugin status and reset

    def _page(self, ui_key):
        return next(p for p in self.p.content_stack.children if p.stack_name == ui_key)

    def test_the_enable_switch_turns_the_plugin_off_and_on(self):
        switch = self._page("dock_taskbar").children[0].children[0]
        self.assertEqual(switch.title, "Enabled")
        self.assertTrue(switch.active)
        switch.set_active(False)
        self.assertEqual(self.handler.updated[-1], (["plugins", "disabled"], ["dock_taskbar"]))
        self.assertEqual(DISABLED, ["dock_taskbar"])

    def test_reset_asks_before_removing_anything(self):
        self.p.helper.on_delete_config_clicked(None, "clock")
        dialog = AlertDialog.instances[-1]
        self.assertTrue(dialog.presented or dialog.calls)
        dialog.emit("response", "cancel")
        self.assertEqual(self.handler.removed, [])

        dialog.emit("response", "accept")
        self.assertEqual(self.handler.removed, [CLOCK])
        self.assertNotIn("clock", self.p.category_rows)
        self.assertIn("dock_taskbar", self.p.category_rows)
        self.assertIn(("set_show_content", (False,), {}), self.p.split_view.calls)

    def test_the_reset_button_is_not_offered_for_appearance(self):
        for group in self._page("theme").children:
            for row in group.children:
                self.assertNotEqual(row.title, "Reset Settings")

    def test_a_missing_config_shows_a_message(self):
        self.handler.config_data = {}
        self.p.config = {}
        self.p.logic.setup_categories()
        self.assertEqual(self.p.content_stack.visible_child, "no_config")
        self.assertEqual(self.p.sidebar_list.children, [])


if __name__ == "__main__":
    unittest.main()
