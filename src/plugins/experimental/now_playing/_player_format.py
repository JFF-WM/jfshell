"""Pure helpers of the media page: times, players, windows and cover colour."""

import colorsys
import re
from typing import Any, Iterable, Mapping, Optional


def format_time(microseconds: int | None) -> str:
    """Format a media time as ``m:ss`` or ``h:mm:ss``.

    Args:
        microseconds: Time in microseconds, as MPRIS reports it.

    Returns:
        The formatted time, ``0:00`` for missing or negative values.
    """
    seconds = max(0, int(microseconds or 0)) // 1_000_000
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def progress_fraction(position: int | None, length: int | None) -> float:
    """Playback progress between 0.0 and 1.0.

    Args:
        position: Current position in microseconds.
        length: Track length in microseconds.

    Returns:
        The fraction played, 0.0 when the length is unknown.
    """
    if not length or length <= 0:
        return 0.0
    return min(1.0, max(0.0, (position or 0) / length))


def estimate_position(
    position: int, elapsed_seconds: float, playing: bool, length: int | None
) -> int:
    """Advance the last reported position while the track is playing.

    Args:
        position: Position in microseconds at the last report.
        elapsed_seconds: Seconds since that report.
        playing: True when the player is playing.
        length: Track length in microseconds, if known.

    Returns:
        The estimated position, capped at the track length.
    """
    if not playing:
        return position
    estimate = position + int(max(0.0, elapsed_seconds) * 1_000_000)
    if length and length > 0:
        return min(estimate, length)
    return estimate


def player_name(service: str) -> str:
    """Readable application name from an MPRIS bus name.

    Args:
        service: Bus name such as ``org.mpris.MediaPlayer2.firefox.instance_1_2``.

    Returns:
        The name, for example ``Firefox``; empty when nothing usable is left.
    """
    rest = service.removeprefix("org.mpris.MediaPlayer2.")
    parts = [p for p in rest.split(".") if p and not p.startswith("instance")]
    if not parts:
        return ""
    name = re.sub(r"[-_]+", " ", parts[-1]).strip()
    return name[:1].upper() + name[1:] if name.islower() else name


def subtitle(data: Mapping[str, Any], service: str) -> str:
    """Artist and application, without the ones nobody filled in."""
    artist = (data.get("artist") or "").strip()
    if artist.lower() == "unknown":
        artist = ""
    return " · ".join(part for part in (artist, player_name(service)) if part)


def state_text(data: Mapping[str, Any]) -> str:
    """``playing`` or where it is paused, for the list of the other players."""
    if data.get("status") == "Playing":
        return "playing"
    position = data.get("position")
    if data.get("status") == "Paused" and isinstance(position, int) and position > 0:
        return f"paused at {format_time(position)}"
    return (data.get("status") or "").lower()


def pick_main(
    players: Mapping[str, Mapping[str, Any]], current: str, playing_before: Iterable[str]
) -> str:
    """The player for the big card.

    One that has just started takes it. Otherwise the current one stays, and when
    it is gone the first that plays, then the first of all, takes its place.
    """
    playing = [name for name, data in players.items() if data["status"] == "Playing"]
    started = [name for name in playing if name not in set(playing_before)]
    if started and current not in started:
        return started[-1]
    if current in players:
        return current
    return (playing or list(players) or [""])[0]


def pick_window(
    windows: Iterable[Mapping[str, Any]], pid: Optional[int], title: str, player: str
) -> Optional[Mapping[str, Any]]:
    """The window of a player: of its process, or else of an application with its
    name; the one with the title of the track first."""
    windows = list(windows)
    own = [w for w in windows if pid and w.get("pid") == pid]
    if not own and player:
        wanted = player.lower()
        own = [w for w in windows if wanted in (w.get("app_id") or "").lower()]
    if not own:
        return None
    title = title.lower()
    titled = [w for w in own if title and title in (w.get("title") or "").lower()]
    return (titled or own)[0]


def cover_colour(
    pixels: bytes, width: int, height: int, stride: int, channels: int
) -> Optional[tuple[int, int, int]]:
    """The strongest colour of a small picture, None when it is nearly grey.

    The hues are counted in twelve groups, the vivid ones weigh more, and the
    group that wins gives its average.
    """
    groups: dict[int, list[float]] = {}
    total = 0.0
    for y in range(height):
        for x in range(width):
            at = y * stride + x * channels
            r, g, b = pixels[at], pixels[at + 1], pixels[at + 2]
            hue, saturation, value = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            weight = (saturation * value) ** 2
            total += weight
            group = groups.setdefault(round(hue * 12) % 12, [0.0, 0.0, 0.0, 0.0])
            for index, part in enumerate((r, g, b, 1.0)):
                group[index] += part * weight
    if total < 0.03 * width * height:
        return None
    best = max(groups.values(), key=lambda group: group[3])
    return tuple(round(part / best[3]) for part in best[:3])


def button_colours(colour: tuple[int, int, int]) -> tuple[str, str]:
    """Background and text of the play button: the colour made light enough to
    stand out on the card, and a dark shade of it."""
    hue, _light, saturation = colorsys.rgb_to_hls(*(part / 255 for part in colour))

    def text(light: float, strength: float) -> str:
        rgb = colorsys.hls_to_rgb(hue, light, strength)
        return "#" + "".join(f"{round(part * 255):02x}" for part in rgb)

    return text(0.68, min(0.85, saturation)), text(0.08, min(0.6, saturation))
