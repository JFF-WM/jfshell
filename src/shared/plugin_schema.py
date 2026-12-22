"""Plugin settings declared in a .kdl file next to the plugin."""

import copy
from typing import Any, Dict, NamedTuple, Optional, Tuple

from src.shared import kdl_config

_TYPES = {
    "bool": (bool, int),
    "int": (int, float),
    "float": (int, float),
    "string": str,
    "list": list,
    "map": dict,
    "any": object,
}


class Setting(NamedTuple):
    type: str
    default: Any = None
    hint: str = ""
    min: Optional[float] = None
    max: Optional[float] = None
    options: Optional[list] = None

    def accepts(self, value: Any) -> bool:
        if self.type == "any":
            return True
        # bool is an int to Python, but not a number to a settings file
        if isinstance(value, bool) and self.type != "bool":
            return False
        if not isinstance(value, _TYPES[self.type]):
            return False
        if self.options and value not in self.options:
            return False
        if self.type == "int" and value != int(value):
            return False
        if self.type == "bool" and value not in (0, 1):
            return False
        if self.min is not None and value < self.min:
            return False
        return self.max is None or value <= self.max

    def resolve(self, value: Any, fallback: Any = None) -> Any:
        """``value`` if the user set a valid one, else the default.

        ``fallback`` is for defaults only known while running, which the file
        leaves out.
        """
        if value is not None and self.accepts(value):
            return value
        return copy.deepcopy(fallback if self.default is None else self.default)


class Schema(NamedTuple):
    plugin_id: str
    description: str
    settings: Dict[Tuple[str, ...], Setting]
    groups: Dict[Tuple[str, ...], str]


def load_schema(path) -> Schema:
    with open(path, encoding="utf-8") as file:
        document = kdl_config.load(file)
    ((plugin_id, body),) = document.items()
    settings, groups = {}, {}

    def walk(nodes, prefix):
        for name, node in nodes.items():
            if name == "description":
                groups[prefix] = node
            elif isinstance(node.get("type"), str):
                setting = Setting(**node)
                if setting.default is not None and not setting.accepts(setting.default):
                    raise ValueError(f"{path}: invalid default for {name}")
                settings[prefix + (name,)] = setting
            else:
                walk(node, prefix + (name,))

    walk(body.get("settings", {}), ())
    return Schema(plugin_id, body.get("description", ""), settings, groups)
