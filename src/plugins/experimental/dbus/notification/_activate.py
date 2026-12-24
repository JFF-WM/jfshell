"""
Click-to-open logic shared by the popup toast (_notify_server_ui) and the
panel history (notify_client).

What a click does, in order:
  1. An explicit ``uri``/``url`` hint is opened with xdg-open.
  2. A file named in the text (a screenshot, a recording, a download) is opened,
     unless the sender takes the click itself (step 3).
  3. If the sender registered a "default" action, ``ActionInvoked(id,
     "default")`` is emitted so the app handles its own activation (this is
     how Telegram, Discord, Thunderbird, ... open the right chat/mail).
  4. The app's window is focused (matched by desktop-entry / app_name against
     the compositor's app_id). When the app handled the click itself (step 3)
     and has several windows, the window it reacted on is focused instead of
     the first one (see _reacted_view).
  5. If no window exists and the app did not register a default action, the
     app is launched from its .desktop file (only when one is found).
  6. The picture sent with the notification is opened.
  7. Last resort: a URL found in the summary/body is opened.
"""

import re
import shlex
from typing import Any, Dict, List, Optional

from ._files import file_in_text, get_hint, hinted_image, target_of, unwrap

URL_REGEX = re.compile(r"(?:https?|ftp|file)://\S+|www\.\S+")

# How long an app that handled the click itself gets to pick its own window.
REACT_DELAY_MS = 300


def extract_first_uri(text: str) -> Optional[str]:
    matches = URL_REGEX.findall(text or "")
    if not matches:
        return None
    uri = matches[0].rstrip(".,;)>\"'")
    if uri.startswith("www.") and "://" not in uri:
        uri = "http://" + uri
    return uri


def parse_actions(actions: Any) -> List[str]:
    """Actions as a flat [id, label, id, label, ...] list. History rows come
    back from SQLite as a JSON string (or a legacy comma-joined string)."""
    actions = unwrap(actions)
    if isinstance(actions, str):
        text = actions.strip()
        if text.startswith("["):
            try:
                import json

                actions = json.loads(text)
            except ValueError:
                actions = text.split(",")
        else:
            actions = text.split(",") if text else []
    if not isinstance(actions, (list, tuple)):
        return []
    return [str(unwrap(a)) for a in actions]


def is_urgent(notification: Dict[str, Any]) -> bool:
    hints = notification.get("hints")
    urgency = unwrap(hints.get("urgency")) if isinstance(hints, dict) else None
    return urgency == 2


def waits_for_answer(notification: Dict[str, Any]) -> bool:
    """An urgent notification stays, unless its app says for how long it shows."""
    return is_urgent(notification) and (notification.get("expire_timeout") or 0) <= 0


def has_default_action(actions: Any) -> bool:
    actions = parse_actions(actions)
    return "default" in actions[::2]


def _norm(name: str) -> str:
    name = (name or "").lower().strip()
    if name.endswith(".desktop"):
        name = name[: -len(".desktop")]
    return name


def app_candidates(notification: Dict[str, Any]) -> List[str]:
    """Identifiers that could name the sending app, best guess first."""
    hints = notification.get("hints") or {}
    out: List[str] = []
    for raw in (
        get_hint(hints, "desktop-entry", "desktop_entry"),
        notification.get("app_name"),
    ):
        name = _norm(raw or "")
        if not name or name in out:
            continue
        out.append(name)
    return out


def _app_id(view: dict) -> str:
    return _norm(view.get("app_id") or "")


def _find_views(panel, candidates: List[str]) -> List[dict]:
    """Every window of the sending app, the best guess first.

    A window whose app_id is exactly a candidate wins over one that only
    contains it (or is contained in it); the candidates come best first.
    """
    try:
        views = panel.ipc.list_windows() or []
    except Exception:
        return []
    named = [(v, _app_id(v)) for v in views]
    named = [(v, app_id) for v, app_id in named if app_id and app_id != "nil"]
    for cand in candidates:
        exact = [v for v, app_id in named if app_id == cand]
        if exact:
            return exact
    for cand in candidates:
        if len(cand) < 3:
            continue
        loose = [v for v, app_id in named if cand in app_id or app_id in cand]
        if loose:
            return loose
    return []


def _find_view(panel, candidates: List[str]) -> Optional[dict]:
    views = _find_views(panel, candidates)
    return views[0] if views else None


def _reacted_view(before: List[dict], after: List[dict]) -> Optional[dict]:
    """The window an app picked by itself after a click, or None.

    An app that handles the click (a browser opening the tab of a web
    notification) acts on one of its windows, which may not be the first one.
    That window shows as urgent, or its title changes with the page.
    """
    for view in after:
        if view.get("urgent"):
            return view
    titles = {v.get("id"): v.get("title") for v in before}
    for view in after:
        old = titles.get(view.get("id"))
        if old is not None and old != view.get("title"):
            return view
    return None


def _focus_when_settled(plugin, candidates: List[str], before: List[dict]) -> None:
    """Focuses the window the app reacted on, after giving it a moment to do so.

    Falls back to the first window, which is what a plain click does.
    """

    def settle() -> bool:
        target = _reacted_view(before, _find_views(plugin, candidates)) or before[0]
        plugin.logger.info(f"Notification click: focusing window {target.get('id')}")
        _focus_view(plugin, target)
        return False  # run once

    try:
        plugin.glib.timeout_add(REACT_DELAY_MS, settle)
    except Exception as e:
        plugin.logger.error(f"Could not wait for the app to react: {e}")
        _focus_view(plugin, before[0])


def _focus_view(plugin, view: dict) -> bool:
    try:
        plugin.ipc.set_focus(view["id"])
        try:
            plugin.compositor_helper.move_cursor_middle(view["id"])
        except Exception:
            pass
        return True
    except Exception as e:
        plugin.logger.error(f"Could not focus view {view.get('id')}: {e}")
        return False


def _launch_app(plugin, notification, candidates: List[str]) -> bool:
    """Start the app from its .desktop file (or, failing that, by name)."""
    try:
        from gi.repository import Gio
    except Exception:
        Gio = None

    app_info = None
    if Gio is not None:
        for cand in candidates:
            try:
                app_info = Gio.DesktopAppInfo.new(f"{cand}.desktop")
            except TypeError:
                app_info = None  # PyGObject raises when there is no such file
            if app_info:
                break
        if not app_info:
            wanted = {c.lower() for c in candidates}
            for info in Gio.AppInfo.get_all():
                ids = {_norm(info.get_id() or ""), (info.get_name() or "").lower()}
                if ids & wanted:
                    app_info = info
                    break
    if app_info and app_info.get_id():
        plugin.cmd.run(f"gtk-launch {shlex.quote(app_info.get_id())}")
        return True
    return False  # no .desktop file: don't guess a shell command


def file_to_open(notification: Dict[str, Any]) -> str:
    """The existing file that the text of ``notification`` names, or ""."""
    return file_in_text(notification.get("body")) or file_in_text(
        notification.get("summary")
    )


def activate_notification(plugin, notification: Dict[str, Any], emit_action=None) -> bool:
    """
    Perform the click action for ``notification``.

    ``plugin`` is any BasePlugin (needs .ipc, .cmd, .logger, .compositor_helper).
    ``emit_action(id, key)`` sends org.freedesktop.Notifications.ActionInvoked.
    Returns True when something was opened/triggered.
    """
    hints = notification.get("hints") or {}
    # History rows carry the id the app was given as "dbus_id" (their "id" is
    # the database row); None means unknown, so nothing can be sent to the app.
    nid = notification["dbus_id"] if "dbus_id" in notification else notification.get("id", 0)

    # 1. explicit link from the sender
    uri = get_hint(hints, "uri", "url")
    if uri:
        plugin.cmd.open_url(uri)
        return True

    handled = False
    delivered = False
    default_registered = has_default_action(notification.get("actions"))
    candidates = app_candidates(notification)
    plugin.logger.info(
        f"Notification {nid} clicked: app={notification.get('app_name')!r} "
        f"candidates={candidates} default_action={default_registered} "
        f"actions={parse_actions(notification.get('actions'))}"
    )

    app_takes_it = default_registered and emit_action is not None and nid is not None

    # 2. a file the text is about
    path = "" if app_takes_it else file_to_open(notification)
    if path:
        plugin.cmd.open_url(target_of(path))
        return True

    # 3. let the app handle its own activation
    if app_takes_it:
        try:
            emit_action(nid, "default")
            handled = True
            delivered = True
        except Exception as e:
            plugin.logger.error(f"Could not emit default action for {nid}: {e}")

    # 4. bring the app's window to the front. An app that took the click in
    #    step 3 and has several windows may have picked one: let it, then
    #    focus that one instead of the first.
    views = _find_views(plugin, candidates) if candidates else []
    if views:
        if handled and len(views) > 1:
            _focus_when_settled(plugin, candidates, views)
        elif _focus_view(plugin, views[0]):
            handled = True

    # 5. nothing running: start it (an app that got the "default" action is
    #    alive and handles it itself, so never double-launch that case; a
    #    click the app could not receive, e.g. a stale history entry, still
    #    launches it)
    if not handled and not delivered and candidates:
        handled = _launch_app(plugin, notification, candidates)

    # 6. the picture, when it is a file
    if not handled:
        picture = hinted_image(hints)
        if "/" in picture:
            plugin.cmd.open_url(picture)
            handled = True

    # 7. a link in the text is better than doing nothing
    if not handled:
        text_uri = extract_first_uri(
            f"{notification.get('summary', '')} {notification.get('body', '')}"
        )
        if text_uri:
            plugin.cmd.open_url(text_uri)
            handled = True

    return handled


# Notifications kept open for their apps (see close_for_apps); the oldest ones
# are closed when there are more than this.
MAX_LIVE_NOTIFICATIONS = 200


def oldest_over_limit(live: Any, limit: int = MAX_LIVE_NOTIFICATIONS) -> List[int]:
    """Ids to close so that at most ``limit`` notifications stay open, oldest first."""
    extra = len(live) - limit
    return list(live)[:extra] if extra > 0 else []


def close_for_apps(server: Any, notification_ids: Any, reason: int = 2) -> List[int]:
    """Tells apps that their notifications were closed.

    A notification that leaves the toast but stays in the panel history is
    still open for its app: a click on it there has to reach the app (a
    browser needs the click to open the page), and an app forgets a
    notification once it is told that it closed. So the app is told when the
    notification leaves the history. Only notifications the server still keeps
    open are reported; the others were closed already.

    Returns the ids that were reported.
    """
    live = getattr(server, "notifications", None)
    emit_closed = getattr(server, "emit_closed", None)
    if emit_closed is None or not isinstance(live, dict):
        return []
    closed = []
    for nid in list(notification_ids):
        if nid in live:
            emit_closed(nid, reason)
            closed.append(nid)
    return closed
