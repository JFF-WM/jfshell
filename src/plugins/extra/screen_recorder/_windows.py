"""The windows that can be recorded, as the popover shows them."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from src.shared.i18n import tr



@dataclass(frozen=True)
class WindowCard:
    """One window: its id for jff, the name of its app, its title and process."""

    id: str
    name: str
    title: str
    pid: Any


def app_name(app_id: str) -> str:
    """A name to read, from an app id: ``org.gnome.Nautilus`` is ``Nautilus``."""
    parts = [part for part in app_id.split(".") if part]
    # com.example.App, but not firefox or a version like foo-1.2
    name = parts[-1] if len(parts) > 2 else app_id
    name = name.replace("-", " ").replace("_", " ").strip()
    return name[:1].upper() + name[1:]


def window_cards(windows: Optional[List[Dict[str, Any]]]) -> List[WindowCard]:
    """The windows of a list as the compositor IPC gives it, None counts as empty.

    Entries without an id are left out.
    """
    cards = []
    for window in windows or []:
        if window.get("id") is None:
            continue
        app_id = str(window.get("app_id") or "")
        app_id = "" if app_id == "nil" else app_id
        title = str(window.get("title") or "").replace("\n", " ").strip()
        name = app_name(app_id) or title or tr("Window")
        cards.append(WindowCard(str(window["id"]), name, title, window.get("pid")))
    return cards
