"""The ready-made modes, and what is kept for each monitor. No GTK, no I/O.

A look is a dictionary with the settings of ``LOOK_KEYS``. A mode only sets the
ones of ``MODE_KEYS``: the peak, the white balance and the gamut mapping belong
to the monitor and stay as they are when the mode changes.
"""

from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple



from src.shared.i18n import tr

from ._client import HdrState

Look = Dict[str, Any]

MODE_KEYS = ("sdr_white", "contrast", "black_level", "saturation", "tone_map")
LOOK_KEYS = MODE_KEYS + ("peak", "white_balance", "gamut_map")
MINE = "mine"


class Mode(NamedTuple):
    key: str
    name: str
    icon: str
    note: str
    look: Look


MODES = (
    Mode(
        "desktop",
        tr("Desktop"),
        "tabler-device-desktop-symbolic",
        tr("Windows as on a normal screen, nothing added"),
        {
            "sdr_white": 203,
            "contrast": 1.0,
            "black_level": 0.0,
            "saturation": 1.0,
            "tone_map": "knee",
        },
    ),
    Mode(
        "movies",
        tr("Movies"),
        "tabler-video-symbolic",
        tr("Dimmer windows and softer highlights, for a dark room"),
        {
            "sdr_white": 120,
            "contrast": 1.0,
            "black_level": 0.0,
            "saturation": 1.0,
            "tone_map": "bt2390",
        },
    ),
    Mode(
        "games",
        tr("Games"),
        "tabler-device-gamepad-2-symbolic",
        tr("Brighter, stronger colors and easier to see in the dark"),
        {
            "sdr_white": 250,
            "contrast": 1.05,
            "black_level": 0.2,
            "saturation": 1.1,
            "tone_map": "knee",
        },
    ),
)


def look_of(state: HdrState) -> Look:
    """The settings a monitor uses now. No ``peak`` means the monitor's own."""
    look: Look = {
        "sdr_white": state.sdr_white,
        "contrast": state.contrast,
        "black_level": state.black_level,
        "saturation": state.saturation,
        "tone_map": state.tone_map,
        "white_balance": list(state.white_balance),
        "gamut_map": state.gamut_map,
    }
    if state.peak_set is not None:
        look["peak"] = state.peak_set
    return look


def _same(one: Any, other: Any) -> bool:
    if isinstance(one, (list, tuple)) and isinstance(other, (list, tuple)):
        return len(one) == len(other) and all(map(_same, one, other))
    if isinstance(one, (int, float)) and isinstance(other, (int, float)):
        return abs(one - other) < 0.005
    return one == other


def mode_of(look: Mapping[str, Any]) -> str:
    """Key of the mode a look is, ``MINE`` when it is none of them."""
    for mode in MODES:
        if all(_same(look.get(key), value) for key, value in mode.look.items()):
            return mode.key
    return MINE


def changes(now: Mapping[str, Any], wanted: Mapping[str, Any]) -> List[Tuple[str, Any]]:
    """The settings of ``wanted`` that differ, in a fixed order."""
    return [
        (key, wanted[key])
        for key in LOOK_KEYS
        if key in wanted and not _same(now.get(key), wanted[key])
    ]


def mode_part(look: Mapping[str, Any]) -> Look:
    """The settings of a look that a mode is made of."""
    return {key: look[key] for key in MODE_KEYS if key in look}


def updated(saved: Optional[Mapping[str, Any]], state: HdrState) -> Dict[str, Any]:
    """What to keep for a monitor after the user changed it. The own mode is only
    replaced by another own look, so picking a ready-made mode never loses it."""
    look = look_of(state)
    entry: Dict[str, Any] = {"enabled": state.requested, "look": look}
    mine = (saved or {}).get(MINE)
    if mode_of(look) == MINE:
        mine = mode_part(look)
    if mine:
        entry[MINE] = dict(mine)
    return entry


def from_old_settings(old: Optional[Mapping[str, Any]]) -> Look:
    """The own mode, from the one set of settings older versions kept for all the
    monitors. Its peak is left out: it was not read from the monitor."""
    mine = {}
    for key in MODE_KEYS:
        value = (old or {}).get(key)
        if value is not None:
            mine[key] = int(value) if key == "sdr_white" else value
    return mine if len(mine) == len(MODE_KEYS) and mode_of(mine) == MINE else {}


def status_text(state: HdrState) -> str:
    """One line for the card of a monitor."""
    if state.active:
        return tr("On · up to {peak} nits", peak=state.peak) if state.peak else tr("On")
    return tr("Not working") if state.requested else tr("Off")
