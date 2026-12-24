"""Which entries the shortcut offers, and how jff gets them. No GTK."""

from typing import Dict, List, Sequence


from src.shared.i18n import trn

from . import _clipboard_helpers as clips

# A longer text is pasted: it is no use as a preview, and jff takes no more than 4000.
INSERTED_BYTES = 2000
NAME_LENGTH = 120


def choices(
    entries: Sequence[clips.Clip], limit: int, pictures: bool
) -> List[clips.Clip]:
    """The newest ``limit`` entries that can be pasted. No passwords."""

    def fits(clip: clips.Clip) -> bool:
        if clip.secret or not clip.content.strip():
            return False
        return pictures or clip.kind != clips.IMAGE

    newest = sorted(
        filter(fits, entries), key=lambda clip: int(clip.time or 0), reverse=True
    )
    return newest[: max(1, limit)]


def as_item(clip: clips.Clip, terminal: bool) -> Dict[str, str]:
    """An entry for ``pick-list``. Without a text jff asks the panel to paste it."""
    name = clips.title_of(clip, NAME_LENGTH)
    lines = clip.content.strip().count("\n")
    if lines and not clip.label and clip.kind not in (clips.IMAGE, clips.FILES):
        name += "  " + trn("(+{n} line)", "(+{n} lines)", lines)
    item = {"name": name}
    pasted = (
        clip.kind in (clips.IMAGE, clips.FILES)
        or len(clip.content.encode()) > INSERTED_BYTES
        # A terminal runs lines that are typed, not those that are pasted.
        or terminal
        and "\n" in clip.content
        # The text field would show what the list hides.
        or clip.hidden_parts
    )
    if not pasted:
        item["text"] = clip.content
    return item
