"""Pure helpers for choosing a window to record.

Nothing here touches the compositor. ``screen_recorder`` fills the window
dropdown from the choices built here, ``_session`` records the one picked.
"""

from typing import Any, Dict, List, Optional, Tuple

NO_WINDOW = "None"


def window_label(window: Dict[str, Any]) -> str:
    """Text that tells one window from another in the dropdown.

    Args:
        window: Entry with ``id``, ``app_id`` and ``title`` as the compositor IPC gives it.

    Returns:
        ``app_id: title (id)``. The id keeps two windows with the same title apart.
    """
    app_id = str(window.get("app_id") or "")
    if app_id == "nil":
        app_id = ""
    title = str(window.get("title") or "").replace("\n", " ").strip()
    if len(title) > 48:
        title = title[:47] + "…"
    text = ": ".join(part for part in (app_id, title) if part) or "window"
    return f"{text} ({window.get('id')})"


def build_window_choices(
    windows: Optional[List[Dict[str, Any]]],
) -> List[Tuple[str, Optional[str]]]:
    """The dropdown entries: ``None`` first, then one per window.

    Args:
        windows: Entries as the compositor IPC lists them; None counts as empty.

    Returns:
        ``(label, window id)`` pairs. ``None`` stands for no window, which is
        recording the monitors. Entries without an id are left out.
    """
    choices: List[Tuple[str, Optional[str]]] = [(NO_WINDOW, None)]
    for window in windows or []:
        window_id = window.get("id")
        if window_id is None:
            continue
        choices.append((window_label(window), str(window_id)))
    return choices
