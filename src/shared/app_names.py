"""What apps call themselves."""

from functools import lru_cache

from gi.repository import Gio  # pyright: ignore

from src.shared.i18n import tr



@lru_cache(maxsize=256)
def app_name(app_id: str) -> str:
    """``Firefox`` for ``firefox``: the name in the app's desktop file."""
    if not app_id:
        return ""
    if app_id == "org.jfshell":
        return tr("Panel")
    name = None
    try:
        info = Gio.DesktopAppInfo.new(f"{app_id}.desktop")
        name = info.get_name() if info else None
    except (AttributeError, TypeError):
        pass
    return name or app_id.split(".")[-1].capitalize()
