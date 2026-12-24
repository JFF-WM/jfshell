"""The language of the interface: English, or the system's when it has a ``.po`` file.

``po/<language>.po`` is read as it is, there is nothing to compile. Only the
standard library is used, so that ``run.py`` can translate its first setup too.
"""

import gettext
import os
import re
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

FOLDER = Path(__file__).resolve().parents[2] / "po"
SYSTEM_FILE = "/etc/locale.conf"
VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")

Key = Tuple[Optional[str], str]
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


class Catalog:
    """The messages of one language."""

    def __init__(self, messages: Dict[Key, List[str]]):
        self.messages = {key: texts for key, texts in messages.items() if all(texts)}
        header = "".join(messages.get((None, ""), []))
        rule = re.search(r"plural=([^;\n]+)", header)
        self.plural: Callable[[int], int] = gettext.c2py(rule[1] if rule else "n != 1")

    def get(self, text: str, ctx: Optional[str]) -> str:
        return self.messages.get((ctx, text), (text,))[0]

    def get_plural(self, one: str, many: str, n: int) -> str:
        texts = self.messages.get((None, one), ())
        form = int(self.plural(n))
        return texts[form] if form < len(texts) else one if n == 1 else many


def parse_po(text: str) -> Dict[Key, List[str]]:
    """``{(context, id): [translation, plural…]}``, without the fuzzy ones."""
    messages: Dict[Key, List[str]] = {}
    for block in re.split(r"\n\s*\n", text):
        if re.search(r"^#,.*\bfuzzy\b", block, re.M):
            continue
        fields: Dict[str, str] = {}
        name = ""
        for line in block.splitlines():
            if line.startswith("#"):
                continue
            keyword = re.match(r"(msg\w+(?:\[\d+\])?)\s", line)
            if keyword:
                name = keyword[1]
                fields[name] = ""
            quoted = _QUOTED.search(line)
            if name and quoted:
                fields[name] += re.sub(
                    r"\\(.)", lambda m: _ESCAPES.get(m[1], m[1]), quoted[1]
                )
        if "msgid" not in fields:
            continue
        texts = [fields[key] for key in sorted(fields) if key.startswith("msgstr")]
        messages[fields.get("msgctxt"), fields["msgid"]] = texts
    return messages


def wanted_languages(env: Mapping[str, str], system_file: str = SYSTEM_FILE) -> List[str]:
    """The languages of the system, the first one is preferred: ``["pt_BR"]``."""
    values = {name: env.get(name, "") for name in VARIABLES}
    if not any(values.values()):
        # A session can start without them.
        try:
            for line in Path(system_file).read_text(encoding="utf-8").splitlines():
                name, _, value = line.partition("=")
                if name.strip() in values:
                    values[name.strip()] = value.strip().strip("\"'")
        except OSError:
            pass
    locale = values["LC_ALL"] or values["LC_MESSAGES"] or values["LANG"]
    # The C library ignores LANGUAGE without a language to begin with, so do we.
    plain = re.sub(r"[.@].*", "", locale)
    if plain in ("", "C", "POSIX"):
        return []
    listed = [part for part in values["LANGUAGE"].split(":") if part]
    return [re.sub(r"[.@].*", "", name) for name in listed or [locale]]


def find_file(languages: List[str], folder: Path = FOLDER) -> Optional[Path]:
    """The file of the first language there is. ``pt_PT`` takes ``pt_BR`` over none."""
    files = {path.stem: path for path in sorted(Path(folder).glob("*.po"))}
    for language in languages:
        base = language.split("_")[0]
        if base == "en":
            return None
        near = [name for name in files if name.split("_")[0] == base]
        for name in (language, base, *near):
            if name in files:
                return files[name]
    return None


def load(path: Optional[Path]) -> Catalog:
    try:
        return Catalog(parse_po(path.read_text(encoding="utf-8")) if path else {})
    except (OSError, ValueError):
        return Catalog({})


_catalog = load(find_file(wanted_languages(os.environ)))


def tr(text: str, ctx: Optional[str] = None, **values: object) -> str:
    """``text`` in the user's language, with ``values`` in its ``{names}``.

    ``ctx`` tells apart equal texts with two translations.
    """
    text = _catalog.get(text, ctx)
    return text.format(**values) if values else text


def trn(one: str, many: str, n: int, **values: object) -> str:
    """The text for ``n`` things; ``{n}`` is the number."""
    return _catalog.get_plural(one, many, n).format(n=n, **values)


def mark(text: str) -> str:
    """Puts a text in the ``.po`` files that ``tr`` gets later from a variable."""
    return text
