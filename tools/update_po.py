#!/usr/bin/env python3
"""Brings ``po/`` up to date with the texts of the shell.

    python tools/update_po.py            update the .pot and every .po
    python tools/update_po.py --check    only say what is missing
    python tools/update_po.py --new de   start another language

Translations stay; texts that are gone are dropped, new ones come in empty.
"""

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["LC_ALL"] = "C.UTF-8"  # the texts themselves, not a translation

from src.plugins.experimental.control_center._values import pretty  # noqa: E402
from src.shared import i18n  # noqa: E402
from src.shared.config_template import default_config  # noqa: E402
from src.shared.plugin_schema import load_schema  # noqa: E402

HEADER = (
    "Project-Id-Version: jfshell\n"
    "Language: {language}\n"
    "MIME-Version: 1.0\n"
    "Content-Type: text/plain; charset=UTF-8\n"
    "Content-Transfer-Encoding: 8bit\n"
    "Plural-Forms: {plural}\n"
)
PLURALS = {"pt_BR": "nplurals=2; plural=(n > 1);", "fr": "nplurals=2; plural=(n > 1);"}


class Text(NamedTuple):
    one: str
    ctx: Optional[str] = None
    many: str = ""


Found = Dict[Text, List[str]]


def python_files() -> List[Path]:
    files = [ROOT / "run.py", *sorted((ROOT / "src").rglob("*.py"))]
    return [path for path in files if "examples" not in path.parts]


def in_calls(tree: ast.AST) -> List[Text]:
    """The texts given to ``tr``, ``trn`` and ``mark``."""
    texts = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        values = [a.value for a in node.args if isinstance(a, ast.Constant)]
        if node.func.id == "trn" and len(values) >= 2:
            texts.append(Text(values[0], many=values[1]))
        elif node.func.id in ("tr", "mark") and values:
            ctx = next((k.value for k in node.keywords if k.arg == "ctx"), None)
            texts.append(
                Text(values[0], ctx.value if isinstance(ctx, ast.Constant) else None)
            )
    return texts


def description(tree: ast.AST) -> str:
    """What a plugin says about itself, which the settings window shows."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != "get_plugin_metadata":
            continue
        known = {}
        for part in ast.walk(node):
            if isinstance(part, ast.Assign) and isinstance(part.targets[0], ast.Name):
                known[part.targets[0].id] = part.value
        for part in ast.walk(node):
            if not isinstance(part, ast.Dict):
                continue
            for key, value in zip(part.keys, part.values):
                if not isinstance(key, ast.Constant) or key.value != "description":
                    continue
                if isinstance(value, ast.Name):
                    value = known.get(value.id, value)
                try:
                    text = ast.literal_eval(value)
                except ValueError:
                    return ""
                return "\n".join(text) if isinstance(text, tuple) else text
    return ""


def hints_of(section: dict) -> List[str]:
    found = []
    for key, value in section.items():
        if isinstance(value, dict):
            found += [pretty(key), *hints_of(value)]
        elif key.endswith("_hint"):
            found.append("\n".join(value) if isinstance(value, tuple) else value)
        else:
            found.append(pretty(key))
    return found


def collect() -> Found:
    found: Found = {}

    def add(text: Text, place: str) -> None:
        if re.search(r"[A-Za-z]", text.one) and place not in found.setdefault(text, []):
            found[text].append(place)

    for path in python_files():
        place = str(path.relative_to(ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for text in in_calls(tree):
            add(text, place)
        if about := description(tree):
            add(Text(about), place)
    for path in sorted((ROOT / "src").rglob("*.kdl")):
        if "examples" in path.parts:
            continue
        place = str(path.relative_to(ROOT))
        schema = load_schema(path)
        texts = [pretty(schema.plugin_id.split(".")[-1]), schema.description]
        texts += [*schema.groups.values(), *(s.hint for s in schema.settings.values())]
        texts += [pretty(key) for keys in schema.settings for key in keys]
        texts += [pretty(key) for keys in schema.groups for key in keys]
        for text in filter(None, texts):
            add(Text(text), place)
    for key in ("plugins", "org.jfshell.panel"):
        for text in hints_of(default_config.get(key, {})):
            add(Text(text), "src/shared/config_template.py")
    return found


def quoted(keyword: str, text: str) -> str:
    def line(part: str) -> str:
        return json.dumps(part, ensure_ascii=False)

    parts = text.splitlines(keepends=True)
    if len(parts) < 2:
        return f"{keyword} {line(text)}"
    return "\n".join([f'{keyword} ""', *map(line, parts)])


def written(found: Found, language: str, old: Dict[i18n.Key, List[str]]) -> str:
    plural = PLURALS.get(language, "nplurals=2; plural=(n != 1);")
    header = "".join(old.get((None, ""), [])) or HEADER.format(
        language=language, plural=plural
    )
    blocks = ['msgid ""\n' + quoted("msgstr", header)]
    for text in sorted(found, key=lambda t: (found[t][0], t.one.lower(), t.ctx or "")):
        lines = [f"#: {place}" for place in found[text]]
        if "{" in text.one:
            lines.append("#, python-brace-format")
        if text.ctx:
            lines.append(quoted("msgctxt", text.ctx))
        lines.append(quoted("msgid", text.one))
        kept = old.get((text.ctx, text.one), [])
        if text.many:
            lines.append(quoted("msgid_plural", text.many))
            forms = kept if len(kept) > 1 else ["", ""]
            lines += [quoted(f"msgstr[{i}]", form) for i, form in enumerate(forms)]
        else:
            lines.append(quoted("msgstr", kept[0] if kept else ""))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def problems(found: Found, messages: Dict[i18n.Key, List[str]]) -> List[str]:
    """Texts without a translation, or whose ``{names}`` differ from the original."""

    def names(text: str) -> Tuple[str, ...]:
        return tuple(sorted(set(re.findall(r"(?<!\{)\{(\w+)\}", text))))

    result = []
    for text in found:
        forms = messages.get((text.ctx, text.one), [])
        if not forms or not all(forms) or (text.many and len(forms) < 2):
            result.append(f"not translated: {text.one!r}")
        elif any(names(form) != names(text.many or text.one) for form in forms):
            result.append(f"other names in {{}}: {text.one!r}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--new", metavar="LANGUAGE")
    options = parser.parse_args()
    found = collect()
    paths = sorted(i18n.FOLDER.glob("*.po"))
    if options.new:
        paths.append(i18n.FOLDER / f"{options.new}.po")
    if not options.check:
        (i18n.FOLDER / "jfshell.pot").write_text(written(found, "", {}), encoding="utf-8")
    missing = 0
    for path in paths:
        old = i18n.parse_po(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not options.check:
            path.write_text(written(found, path.stem, old), encoding="utf-8")
        for problem in problems(found, old):
            missing += 1
            print(f"{path.name}: {problem}")
    print(f"{len(found)} texts, {missing} to do")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
