"""Pure helpers of the volume page."""

from src.shared.i18n import tr



# Sliders go past 100%, where the sound may distort.
MAX_PERCENT = 150


def boost_class(percent: int) -> str:
    """CSS class of a slider above 100%, else ``""``."""
    return f"boost-{percent}" if percent > 100 else ""


def boost_css(color: str) -> str:
    """Paints the part of a slider above 100%, for every level it can have.

    CSS only knows the filled part as a whole, so each level says where in it
    the 100% is.
    """
    return "\n".join(
        f"scale.{boost_class(level)} > trough > highlight {{ background-image: "
        f"linear-gradient(to right, transparent {10000 / level:.2f}%, "
        f"{color} {10000 / level:.2f}%); }}"
        for level in range(101, MAX_PERCENT + 1)
    )


def hidden_text(count: int, showing: bool) -> str:
    """The button under the applications, for the ones the user hid."""
    apps = tr("1 hidden app") if count == 1 else tr("{count} hidden apps", count=count)
    return tr("Showing {apps}", apps=apps) if showing else apps


def chip_rows(names: list, longest: int, room: int) -> list:
    """Indexes of ``names`` split into rows of buttons.

    ``longest`` is where a name is cut and ``room`` the characters of a row; a
    button takes about 5 more than its text.
    """
    rows, used = [[]], 0
    for index, name in enumerate(names):
        size = min(len(name), longest) + 5
        if rows[-1] and used + size > room:
            rows.append([])
            used = 0
        rows[-1].append(index)
        used += size
    return [row for row in rows if row]
