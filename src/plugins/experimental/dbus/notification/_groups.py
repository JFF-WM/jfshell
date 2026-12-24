"""How the notification history is put together: by app, then by sender.

Pure functions: no database, no GTK. A notification is the dictionary that the
history gives, the newest first.
"""

import re
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, NamedTuple, Optional



from src.shared.i18n import tr

from ._files import file_in_text, hinted_image, target_of

Notification = Dict[str, Any]

SCREENSHOTS = "screenshots"
_PICTURE_NAME = re.compile(r"/\S.*\.(png|jpe?g|webp|avif)\b", re.IGNORECASE)
# Names that say nothing about who sent it
_NAMELESS = ("", "notify-send")


class Thread(NamedTuple):
    """Notifications in a row with the same title: one conversation."""

    title: str
    items: List[Notification]


class Group(NamedTuple):
    key: str
    title: str
    items: List[Notification]

    @property
    def is_screenshots(self) -> bool:
        return self.key == SCREENSHOTS


def picture_of(notification: Notification) -> str:
    """The picture a notification is about, "" without one or when it is gone."""
    path = file_in_text(notification.get("body"))
    if path and target_of(path) == path and _PICTURE_NAME.search(path):
        return path
    image = hinted_image(notification.get("hints"))
    return image if "/" in image else ""


def is_screenshot(notification: Notification) -> bool:
    """A saved screenshot, also when its file was deleted since."""
    if "screenshot" not in (notification.get("summary") or "").lower():
        return False
    return bool(
        picture_of(notification) or _PICTURE_NAME.search(notification.get("body") or "")
    )


def app_title(name: str) -> str:
    """Readable name of an app."""
    name = (name or "").strip()
    if name.lower() in _NAMELESS:
        return tr("Other")
    return name[:1].upper() + name[1:] if name.islower() and len(name) > 3 else name


def group_by_app(notifications: Iterable[Notification]) -> List[Group]:
    """One group for each app and one for the screenshots, the group with the
    newest notification first."""
    groups: Dict[str, Group] = {}
    for item in notifications:
        if is_screenshot(item):
            key, title = SCREENSHOTS, tr("Screenshots")
        else:
            title = app_title(item.get("app_name") or "")
            key = "app:" + title.lower()
        groups.setdefault(key, Group(key, title, [])).items.append(item)
    return list(groups.values())


def threads(items: Iterable[Notification]) -> List[Thread]:
    """Joins the notifications of one sender, the sender heard last first."""
    found: Dict[str, Thread] = {}
    for item in items:
        title = (item.get("summary") or "").strip()
        found.setdefault(title, Thread(title, [])).items.append(item)
    return list(found.values())


def local_time(timestamp: str) -> Optional[datetime]:
    """The moment of a history row; the database keeps it in UTC."""
    try:
        moment = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    return moment.replace(tzinfo=timezone.utc).astimezone()


def time_text(timestamp: str, today: date) -> str:
    """``07:55`` today, ``Yesterday 07:55``, or the date."""
    moment = local_time(timestamp)
    if moment is None:
        return ""
    days = (today - moment.date()).days
    if days <= 0:
        return moment.strftime("%H:%M")
    if days == 1:
        return f"{tr('Yesterday')} {moment:%H:%M}"
    return moment.strftime("%d/%m %H:%M")


def cleared_text(count: int) -> str:
    return (
        tr("Notification cleared")
        if count == 1
        else tr("{count} notifications cleared", count=count)
    )
