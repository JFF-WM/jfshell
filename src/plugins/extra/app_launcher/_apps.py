"""Which apps the launcher shows and in what order. No GTK, no I/O.

An app is an object of the scanner: ``get_id()``, ``get_name()``,
``get_generic_name()`` and ``get_keywords()``.
"""

import shlex
import unicodedata
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src.shared.i18n import tr



# Matches below this are only shown when nothing better was found.
_WEAK = 20


def plain(text: Optional[str]) -> str:
    """Lower case without accents, so "calculo" finds "Cálculo"."""
    split = unicodedata.normalize("NFKD", (text or "").casefold())
    return "".join(ch for ch in split if not unicodedata.combining(ch)).strip()


def _in_order(query: str, text: str) -> bool:
    """Every letter of ``query`` shows up in ``text`` in the same order."""
    letters = iter(text)
    return all(letter in letters for letter in query)


def score(query: str, app: Any) -> int:
    """How well an app fits what was typed, 0 for not at all."""
    query = plain(query)
    if not query:
        return 0
    name = plain(app.get_name())
    words = name.replace("-", " ").replace(".", " ").split()
    if name == query:
        return 100
    if name.startswith(query):
        return 90
    if any(word.startswith(query) for word in words):
        return 80
    if len(query) > 1 and "".join(word[0] for word in words).startswith(query):
        return 70
    # "goo chr" finds Google Chrome
    parts = query.split()
    if len(parts) > 1 and all(any(w.startswith(p) for w in words) for p in parts):
        return 65
    if query in name:
        return 60
    about = [app.get_generic_name(), *app.get_keywords()]
    about_words = [word for text in about for word in plain(text).split()]
    if any(word.startswith(query) for word in about_words):
        return 40
    if len(query) > 2 and query in plain(app.get_id().removesuffix(".desktop")):
        return 30
    if len(query) > 2 and _in_order(query, name):
        return 10
    return 0


def search(query: str, apps: Iterable[Any], recent: Iterable[str] = ()) -> List[Any]:
    """The apps that fit, the best first; among equals the one used last."""
    order = {app_id: index for index, app_id in enumerate(recent)}
    found = [(score(query, app), app) for app in apps]
    found = [(points, app) for points, app in found if points]
    if any(points >= _WEAK for points, _app in found):
        found = [(points, app) for points, app in found if points >= _WEAK]
    found.sort(
        key=lambda pair: (
            -pair[0],
            order.get(pair[1].get_id(), len(order)),
            plain(pair[1].get_name()),
        )
    )
    return [app for _points, app in found]


def by_name(apps: Iterable[Any]) -> List[Any]:
    return sorted(apps, key=lambda app: (plain(app.get_name()), app.get_id()))


def dock_desktop_id(item: Mapping[str, Any]) -> str:
    """The .desktop file of a launcher of the dock, "" when it has none."""
    if item.get("desktop_file"):
        return str(item["desktop_file"])
    try:
        words = shlex.split(str(item.get("cmd") or ""))
    except ValueError:
        words = []
    name = ""
    if len(words) == 2 and words[0] == "gtk-launch":
        name = words[1]
    elif item.get("app_id"):
        name = str(item["app_id"])
    return name if not name or name.endswith(".desktop") else f"{name}.desktop"


def first_pins(dock: Any, apps: Mapping[str, Any], limit: int) -> List[str]:
    """What is pinned until the user pins something: the apps of the dock."""
    items = dock.values() if isinstance(dock, dict) else dock or []
    ids = [dock_desktop_id(item) for item in items if isinstance(item, dict)]
    return [i for i in dict.fromkeys(ids) if i in apps][:limit]


def recent_apps(
    recent: Iterable[str], apps: Mapping[str, Any], pinned: Iterable[str], limit: int
) -> List[Any]:
    """The apps used last that are not pinned anyway."""
    skip = set(pinned)
    return [apps[i] for i in recent if i in apps and i not in skip][:limit]


def ago_text(then: Optional[float], now: float) -> str:
    """``opened 10 min ago``, "" when it was never opened from here."""
    if not then:
        return ""
    minutes = max(0, int((now - then) / 60))
    if minutes < 1:
        return tr("opened just now")
    if minutes < 60:
        return tr("opened {minutes} min ago", minutes=minutes)
    hours = minutes // 60
    if hours < 24:
        return tr("opened {hours} h ago", hours=hours)
    days = hours // 24
    return (
        tr("opened yesterday") if days == 1 else tr("opened {days} days ago", days=days)
    )


def new_hits(hits: Iterable[Dict], installed: Iterable[str], limit: int) -> List[Dict]:
    """The Flathub results that are not installed."""
    have = {i.removesuffix(".desktop").lower() for i in installed}
    found = [
        hit
        for hit in hits
        if (hit.get("app_id") or "") and hit["app_id"].lower() not in have
    ]
    return found[:limit]
