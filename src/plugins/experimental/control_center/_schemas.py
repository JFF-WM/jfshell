"""What the settings window knows from the plugins' .kdl files. No GTK here."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

# next to src/panel.py
PANEL_SCHEMA = Path(__file__).resolve().parents[3] / "panel.kdl"

_EMPTY = {"list": [], "map": {}, "bool": False}


def discover(directories, logger, extra=()) -> dict:
    """``{plugin_id: Schema}`` of every .kdl file that sits next to a plugin.

    ``extra`` are files of the shell itself, outside the plugin directories.
    """
    from src.shared.plugin_schema import load_schema

    schemas = {}
    paths = [Path(path) for path in extra]
    for directory in directories:
        paths += sorted(Path(directory).rglob("*.kdl"))
    for path in paths:
        if not path.with_suffix(".py").is_file():
            continue
        try:
            schema = load_schema(path)
        except Exception as e:
            logger.warning(f"Control Center: cannot read {path}: {e}")
            continue
        schemas[schema.plugin_id] = schema
    return schemas


def shown_value(setting, value: Any) -> Any:
    """What a control shows: the user's value if valid, else the default."""
    if value is None or not setting.accepts(value):
        value = setting.default
    if value is None:
        # only known while the plugin runs
        return copy.deepcopy(_EMPTY.get(setting.type, ""))
    convert = {"bool": bool, "int": int, "float": float}.get(setting.type)
    return convert(value) if convert else copy.deepcopy(value)


def page_data(section: dict, schema) -> dict:
    """The declared settings in file order, then whatever else the user has."""
    data: dict = {}
    for path, setting in schema.settings.items():
        value: Any = section
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        node = data
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = shown_value(setting, value)

    def add_others(target: dict, source: dict) -> None:
        for key, value in source.items():
            if key not in target:
                target[key] = copy.deepcopy(value)
            elif isinstance(target[key], dict) and isinstance(value, dict):
                add_others(target[key], value)

    add_others(data, section)
    return data


def hint_tree(base: dict, schemas: dict) -> dict:
    """``base`` (the hints of the panel) with the descriptions of the schemas."""
    tree = copy.deepcopy(base)
    for plugin_id, schema in schemas.items():
        section = tree.get(plugin_id)
        if not isinstance(section, dict):
            section = tree[plugin_id] = {}
        if schema.description:
            section.setdefault("_section_hint", schema.description)
        described = dict(schema.groups)
        described.update({p: s.hint for p, s in schema.settings.items() if s.hint})
        for path, hint in described.items():
            if not path:
                continue
            node = section
            for key in path[:-1]:
                if not isinstance(node.get(key), dict):
                    node[key] = {}
                node = node[key]
            node[f"{path[-1]}_hint"] = hint
    return tree


def apply_values(section: dict, widgets: dict, shown: dict, read) -> None:
    """Puts what the controls hold into ``section``.

    A setting the user does not have yet is added only when it was changed, so
    saving a page does not copy every default into config.kdl.
    """
    for key, widget in widgets.items():
        if key == "_dynamic_fields":
            continue
        if isinstance(widget, dict):
            child = section.get(key)
            is_new = not isinstance(child, dict)
            if is_new:
                child = {}
            apply_values(child, widget, shown.get(key) or {}, read)
            if is_new and child:
                section[key] = child
            continue
        if isinstance(widget, list):
            items = copy.deepcopy(section.get(key, shown.get(key)))
            if not isinstance(items, list):
                continue
            for item, entries in zip(items, widget):
                for field in ("cmd", "name"):
                    entry = entries.get(f"{field}_entry")
                    if entry:
                        item[field] = read(entry)
            value = items
        else:
            value = read(widget)
        if value is not None and (key in section or value != shown.get(key)):
            section[key] = value
