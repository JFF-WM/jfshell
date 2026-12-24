"""What the live spot can show, and which of it. No GTK and no panel in here.

Every source (a recording, a reminder, the microphone...) gives an ``Item``. The
``Chooser`` picks one: something new takes the spot when it matters at least as
much as what is there, and else nothing moves until that one is over.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from src.shared.i18n import tr



RECORDING, REMINDER, MICROPHONE, CAST, MEDIA, UPDATE, IDLE = range(7)

# A paused player keeps its place this long.
PAUSED_SECONDS = 300
# Scrolling to the weather is a glance: then what goes on comes back.
GLANCE_SECONDS = 15

# Programs that listen all the time without anyone talking.
ALWAYS_LISTENING = {"cava", "easyeffects", "noisetorch", "pavucontrol", "pwvucontrol"}


@dataclass(frozen=True)
class Action:
    """A button of an item, with an icon or with words."""

    name: str
    tip: str
    icon: str = ""
    words: str = ""


@dataclass(frozen=True)
class Item:
    key: str
    kind: int
    icon: str
    title: str
    detail: str = ""
    # Colour of the tile behind the icon, "" for none
    tone: str = ""
    actions: Tuple[Action, ...] = ()
    progress: Optional[float] = None
    # Address of a picture shown instead of the icon
    art: str = ""


def clock(seconds: float) -> str:
    """``4:12`` or ``1:04:12``."""
    minutes, secs = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def recording_item(what: str, seconds: float, paused: bool) -> Item:
    state = tr("Paused") if paused else tr("Recording")
    return Item(
        key="recording",
        kind=RECORDING,
        icon="tabler-player-record-symbolic",
        title=f"{state} · {clock(seconds)}",
        detail=what or tr("The screen"),
        tone="amber" if paused else "red",
        actions=(
            Action(
                "pause",
                tr("Go on recording") if paused else tr("Pause the recording"),
                icon=f"tabler-player-{'play' if paused else 'pause'}-symbolic",
            ),
            Action("stop", tr("End the recording"), words=tr("Stop")),
        ),
    )


def wait_words(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return tr("in less than a minute")
    return tr("in {minutes} min", minutes=minutes)


def reminder_item(note_id: int, title: str, at: int, now: float) -> Item:
    return Item(
        key=f"note:{note_id}:{at}",
        kind=REMINDER,
        icon="tabler-bell-symbolic",
        title=title,
        detail=f"{wait_words(at - now)} · {datetime.fromtimestamp(at):%H:%M}",
        tone="amber",
        actions=(
            Action("done", tr("Done, no need to be reminded"), words=tr("Done")),
            Action("later", tr("Remind 10 minutes later"), words=tr("+10 min")),
        ),
    )


def microphone_item(app: str, seconds: float, muted: bool) -> Item:
    return Item(
        key=f"microphone:{app}",
        kind=MICROPHONE,
        icon=f"tabler-microphone{'-off' if muted else ''}-symbolic",
        title=tr("Microphone muted") if muted else tr("Microphone in use"),
        detail=f"{app} · {clock(seconds)}",
        tone="grey" if muted else "green",
        actions=(
            Action(
                "mute",
                tr("Turn the microphone on") if muted else tr("Mute the microphone"),
                words=tr("Unmute") if muted else tr("Mute"),
            ),
        ),
    )


def cast_item(seconds: float) -> Item:
    return Item(
        key="cast",
        kind=CAST,
        icon="tabler-device-mobile-symbolic",
        title=tr("Phone on screen"),
        detail=clock(seconds),
        tone="blue",
        actions=(Action("stop", tr("End the phone cast"), words=tr("Stop")),),
    )


def update_item(seconds: float) -> Item:
    return Item(
        key="update",
        kind=UPDATE,
        icon="tabler-download-symbolic",
        title=tr("Updating the system"),
        detail=tr("In the terminal · {clock}", clock=clock(seconds)),
        tone="blue",
    )


def media_item(
    player: str, name: str, data: Mapping[str, Any], since_read: float
) -> Item:
    """``since_read`` is how long ago the player told its position, in seconds."""
    playing = data.get("status") == "Playing"
    length = (data.get("length") or 0) / 1e6
    position = data.get("position")
    artist = (data.get("artist") or "").strip()
    who = artist if artist and artist.lower() != "unknown" else name
    progress = None
    detail = who
    if length > 0 and isinstance(position, int):
        at = min(length, position / 1e6 + (since_read if playing else 0))
        progress = at / length
        detail = " · ".join(filter(None, (who, f"{clock(at)} / {clock(length)}")))
    actions = [
        Action(
            "play_pause",
            tr("Pause") if playing else tr("Play"),
            icon=f"tabler-player-{'pause' if playing else 'play'}-symbolic",
        )
    ]
    if data.get("can_prev"):
        actions.insert(
            0,
            Action("previous", tr("Previous"), icon="tabler-player-skip-back-symbolic"),
        )
    if data.get("can_next"):
        actions.append(
            Action("next", tr("Next"), icon="tabler-player-skip-forward-symbolic")
        )
    return Item(
        key=f"media:{player}",
        kind=MEDIA,
        icon="tabler-music-symbolic",
        title=data["title"],
        detail=detail,
        tone="purple",
        actions=tuple(actions),
        progress=progress,
        art=data.get("art_url") or "",
    )


def weather_icon(symbol: str) -> str:
    """The icon of a MET Norway symbol code such as ``lightrainshowers_day``."""
    base, _, variant = (symbol or "").partition("_")
    night = variant == "night"
    for part, icon in (
        ("thunder", "cloud-storm"),
        ("snow", "cloud-snow"),
        ("sleet", "cloud-snow"),
        ("rain", "cloud-rain"),
        ("fog", "cloud-fog"),
    ):
        if part in base:
            return f"tabler-{icon}-symbolic"
    if base in ("clearsky", "fair"):
        return "tabler-moon-symbolic" if night else "tabler-sun-symbolic"
    return "tabler-cloud-symbolic"


def sky_words(
    label: str, rain_from: Optional[datetime], now: datetime, symbol: str = ""
) -> str:
    """``partly cloudy``, or when the rain comes if it does not rain yet."""
    label = label[:1].lower() + label[1:]
    wet = any(word in symbol for word in ("rain", "sleet", "snow"))
    if rain_from is None or wet or (rain_from - now).total_seconds() < 600:
        return label
    return tr("rain at {rain_from}", rain_from=f"{rain_from:%H:%M}")


def idle_item(temperature: str, sky: str, symbol: str, detail: str) -> Item:
    return Item(
        key="idle",
        kind=IDLE,
        icon=weather_icon(symbol),
        title=f"{temperature}, {sky}" if sky else temperature,
        detail=detail,
    )


def next_note_item(title: str, when: str) -> Item:
    """For a panel without the weather."""
    return Item(
        key="idle", kind=IDLE, icon="tabler-calendar-symbolic", title=title, detail=when
    )


@dataclass(frozen=True)
class Listening:
    """A program that takes sound from a microphone."""

    pid: int
    app: str
    source: int
    muted: bool


def listeners(
    streams: Iterable[Mapping[str, Any]],
    sources: Mapping[int, Mapping[str, Any]],
    ignored: Iterable[str],
    own: Iterable[int] = (),
) -> List[Listening]:
    """Who uses a microphone, one entry per program.

    Args:
        streams: ``app``, ``binary``, ``pid``, ``source`` and ``paused`` of every
            stream that records.
        sources: Number of each source -> ``monitor`` (it is the sound of an
            output, not a microphone) and ``muted``.
        ignored: Names of programs to leave out, in any case.
        own: Processes of the panel, such as the level meter of the recorder.
    """
    skip = ALWAYS_LISTENING | {name.strip().lower() for name in ignored}
    own = set(own)
    found: Dict[str, Listening] = {}
    for stream in streams:
        source = sources.get(stream["source"])
        if source is None or source["monitor"] or stream["paused"]:
            continue
        app = stream["app"] or stream["binary"] or tr("An app")
        names = {app.lower(), stream["binary"].lower()}
        if names & skip or app.lower().startswith("jfshell") or stream["pid"] in own:
            continue
        found.setdefault(
            app, Listening(stream["pid"], app, stream["source"], source["muted"])
        )
    return list(found.values())


class Chooser:
    """Which item has the spot."""

    def __init__(self) -> None:
        self.shown = ""
        self.hidden: Set[str] = set()
        self._known: Set[str] = set()
        self._glance_until = 0.0

    def choose(self, items: Sequence[Item], now: float) -> Tuple[List[Item], int]:
        """The items there are, the most urgent first, and the index of the one to
        show (-1 for none). ``now`` is any clock that only goes forward."""
        keys = {item.key for item in items}
        self.hidden &= keys
        order = sorted(
            (i for i in items if i.key not in self.hidden), key=lambda i: i.kind
        )
        started = [i for i in order if i.key not in self._known and i.kind != IDLE]
        self._known = keys
        if not order:
            self.shown = ""
            return [], -1
        current = next((i for i in order if i.key == self.shown), None)
        glance_over = (
            current is not None
            and current.kind == IDLE
            and now >= self._glance_until
        )
        if current is None or glance_over:
            current = order[0]
        if started and started[0].kind <= current.kind:
            current = started[0]
        self.shown = current.key
        return order, order.index(current)

    def step(self, order: Sequence[Item], by: int, now: float) -> None:
        """The wheel: the item after or before the one shown."""
        keys = [item.key for item in order]
        if self.shown not in keys or len(keys) < 2:
            return
        at = min(len(keys) - 1, max(0, keys.index(self.shown) + by))
        self.shown = keys[at]
        self._glance_until = now + GLANCE_SECONDS

    def hide(self, key: str) -> None:
        """Not shown again until it is over."""
        self.hidden.add(key)
