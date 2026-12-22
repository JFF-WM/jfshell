import ast
from pathlib import Path

import pytest

from src.shared.plugin_schema import Setting, load_schema

PLUGINS = Path(__file__).parents[2] / "src/plugins"
SCHEMAS = sorted(PLUGINS.rglob("*.kdl"))


def _keys_read(path):
    """Literal keys passed to ``setting()`` in a Python file."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "setting":
            try:
                key = ast.literal_eval(node.args[0])
            except (ValueError, IndexError):
                continue
            yield (key,) if isinstance(key, str) else tuple(key)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.stem)
def test_schema_loads_and_sits_next_to_its_plugin(path):
    schema = load_schema(path)
    assert schema.plugin_id.startswith("org.jfshell.")
    assert path.with_suffix(".py").is_file()


@pytest.mark.parametrize(
    "path", sorted(PLUGINS.rglob("*.py")), ids=lambda p: str(p.relative_to(PLUGINS))
)
def test_every_setting_read_is_declared(path):
    keys = set(_keys_read(path))
    if not keys or path.name == "_base.py":
        return
    schema = path.with_suffix(".kdl")
    if not schema.is_file():
        # a helper module reads through its plugin, the only schema of the folder
        (schema,) = path.parent.glob("*.kdl")
    assert keys <= set(load_schema(schema).settings)


def test_invalid_user_values_fall_back_to_the_default():
    width = Setting("int", 980, "", min=400)
    assert width.resolve(None) == 980
    assert width.resolve(1200) == 1200
    for bad in ("wide", True, 10):
        assert width.resolve(bad) == 980


def test_default_list_is_not_shared():
    icons = Setting("list", ["a"], "")
    icons.resolve(None).append("b")
    assert icons.default == ["a"]


def test_invalid_default_is_rejected(tmp_path):
    path = tmp_path / "x.kdl"
    path.write_text('x {\n settings {\n  a {\n type "int"\n default "n"\n hint ""\n }\n }\n}\n')
    with pytest.raises(ValueError):
        load_schema(path)


def test_the_panel_declares_its_settings_like_the_plugins():
    from src.core.panel_mode import PANEL_MODES, SINGLE_DEFAULT_HEIGHT

    settings = load_schema(PLUGINS.parent / "panel.kdl").settings
    assert settings[("mode",)].options == list(PANEL_MODES)
    assert settings[("mode",)].resolve("sideways") == "classic"
    assert settings[("single", "height")].default == SINGLE_DEFAULT_HEIGHT
    assert settings[("single", "height")].accepts(40.0)
    assert {("top", "height"), ("bottom", "height")} <= set(settings)
