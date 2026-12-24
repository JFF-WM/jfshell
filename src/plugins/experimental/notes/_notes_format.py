"""Pure text helpers for the notes dialog: stored content, ages and reminders."""

import re
import time
from datetime import datetime

from src.shared.i18n import tr



STAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$", re.DOTALL)


def new_stamp(now=None) -> str:
    """Local ``YYYY-MM-DD HH:MM:SS`` stamp stored in front of a note title."""
    moment = datetime.now() if now is None else datetime.fromtimestamp(now)
    return moment.strftime(STAMP_FORMAT)


def split_content(content: str):
    """Split stored content into ``(created_stamp, title)``.

    Notes are stored as ``"<stamp> <title>"``. Content without a leading stamp
    gives ``(None, content)``.
    """
    match = _STAMP_RE.match(content or "")
    if match:
        return match.group(1), match.group(2).strip()
    return None, (content or "").strip()


def join_content(stamp, title: str) -> str:
    """Inverse of :func:`split_content`."""
    return f"{stamp} {title}" if stamp else title


def format_created(stamp) -> str:
    """``Nov 23, 14:02`` for a stored stamp, or the raw stamp if unparsable."""
    if not stamp:
        return ""
    try:
        return datetime.strptime(stamp, STAMP_FORMAT).strftime(tr("%b %d, %H:%M"))
    except ValueError:
        return stamp


def format_age(timestamp, now=None) -> str:
    """How long ago ``timestamp`` (unix seconds) was: ``Just now``, ``3 min ago``,
    ``2 h ago``, ``4 days ago``, then a date such as ``Nov 14``."""
    if timestamp is None:
        return ""
    now = time.time() if now is None else now
    delta = max(0, int(now - timestamp))
    if delta < 60:
        return tr("Just now")
    if delta < 3600:
        return tr("{delta} min ago", delta=delta // 60)
    if delta < 86400:
        return tr("{delta} h ago", delta=delta // 3600)
    if delta < 7 * 86400:
        days = delta // 86400
        return (
            tr("{days} day ago", days=days)
            if days == 1
            else tr("{days} days ago", days=days)
        )
    then = datetime.fromtimestamp(timestamp)
    if then.year != datetime.fromtimestamp(now).year:
        return then.strftime(tr("%b %d, %Y"))
    return then.strftime(tr("%b %d"))


def format_interval(seconds: int) -> str:
    """``5 min``, ``1 h``, ``1 h 30 min`` or ``2 days`` for a repeat interval."""
    minutes = max(1, int(seconds) // 60)
    if minutes < 60:
        return tr("{minutes} min", minutes=minutes)
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return (
            tr("{hours} h {rest} min", hours=hours, rest=rest) if rest else f"{hours} h"
        )
    days = hours // 24
    return tr("{days} day", days=days) if days == 1 else tr("{days} days", days=days)


def format_countdown(remind_at: int, now=None) -> str:
    """``now``, ``in 4 min``, ``in 2 h`` or ``in 3 days`` until ``remind_at``."""
    now = time.time() if now is None else now
    delta = int(remind_at - now)
    if delta <= 0:
        return tr("now")
    if delta < 60:
        return tr("in less than a minute")
    if delta < 3600:
        return tr("in {delta} min", delta=delta // 60)
    if delta < 86400:
        return tr("in {delta} h", delta=delta // 3600)
    return tr("in {delta} days", delta=delta // 86400)


def reminder_summary(remind_at: int, interval: int, remaining: int, now=None) -> str:
    """One line describing an active reminder, or ``""`` when none is set."""
    if remaining <= 0 or remind_at <= 0:
        return ""
    times = (
        tr("1 time left")
        if remaining == 1
        else tr("{remaining} times left", remaining=remaining)
    )
    return tr(
        "Next {countdown} • every {interval} • {times}",
        countdown=format_countdown(remind_at, now),
        interval=format_interval(interval),
        times=times,
    )


def matches_query(query: str, title: str, description: str) -> bool:
    """True when every word of ``query`` occurs in the title or description."""
    terms = (query or "").lower().split()
    if not terms:
        return True
    haystack = f"{title}\n{description}".lower()
    return all(term in haystack for term in terms)
