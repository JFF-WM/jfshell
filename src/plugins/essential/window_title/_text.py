"""Pure helpers of the window title plugin."""

from typing import Optional

APP = "app"


def clean_app_id(window: Optional[dict]) -> str:
    """The window's app id, or ``""`` (jff reports a missing one as "nil")."""
    app_id = (window or {}).get("app_id")
    return app_id if isinstance(app_id, str) and app_id != "nil" else ""


def shown_text(mode: str, title: str, app_name: str, app_id: str) -> str:
    """The text for a window: its title or its app's name, else the closest it has."""
    title = " ".join((title or "").split())
    app = app_name or app_id.replace("-", " ")
    return (app or title) if mode == APP else (title or app)


def shorten(text: str, limit: int) -> str:
    """
    Cut a text longer than ``limit``. Done on the text, not with Pango
    ellipsizing: an ellipsized label can be squeezed below its text whenever the
    panel is short of room.
    """
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "\u2026"
