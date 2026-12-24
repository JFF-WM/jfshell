"""What a copied text is and what can be made of it. Nothing here touches GTK."""

import colorsys
import json
import mimetypes
import os
import re
import string
import time
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

LINK, COLOR, IMAGE, FILES, CODE, TEXT = "link", "color", "image", "files", "code", "text"
KIND_NAMES = {
    LINK: "Link",
    COLOR: "Color",
    IMAGE: "Image",
    FILES: "File",
    CODE: "Code",
    TEXT: "Text",
}

# Parameters that only tell a site where the visitor came from
_TRACKING = re.compile(
    r"^(utm_\w+|fbclid|gclid|gbraid|wbraid|dclid|msclkid|yclid|igshid|igsh|mc_eid|"
    r"mc_cid|twclid|ttclid|_hsenc|_hsmi|vero_id|oly_enc_id|oly_anon_id|si|ref_src|"
    r"ref_url|spm|mkt_tok)$"
)
# "si" and the like mean something else on most sites
_ONLY_ON = {"si": ("youtube.com", "youtu.be", "spotify.com")}

_TOKEN = re.compile(
    r"^(gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|sk-[\w-]{20,}|"
    r"xox[abpr]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|"
    r"eyJ[\w-]+\.eyJ[\w-]+\.[\w-]+)$"
)

_CODE_LINE = re.compile(
    r"(^\s*(def|class|import|from|fn|let|const|var|function|return|if|for|while|"
    r"pub|use|struct|impl|public|private|static|#include|SELECT|INSERT|UPDATE)\b.*"
    r"[({;:=<>\"'.]|[;{}]\s*$|^\s*(//|/\*|<\w+[ >/])|=>|->|::|\)\s*:$)"
)
_COMMAND = re.compile(
    r"^\s*\$?\s*(sudo|git|cargo|npm|pnpm|yarn|pip|pacman|yay|paru|apt|dnf|cd|ls|cat|"
    r"grep|rg|find|chmod|chown|curl|wget|ssh|scp|rsync|docker|podman|systemctl|"
    r"journalctl|make|python3?|jff|mkdir|rm|cp|mv|sed|awk)\s+[-./~\w]"
)
_DEFINITION = re.compile(
    r"^\s*(async def|def|class|fn|pub fn|function|struct|impl|interface)\s+\w.*[:{(]\s*$",
    re.M,
)
# Words that a sentence starts with too ("make sure that", "find out")
_PROSE = re.compile(r"[.!?]$|,\s|(?<![-\w])(the|a|an|to|that|you|is|o|os|uma?|que|para)\b", re.I)


@dataclass
class Clip:
    """One entry of the history."""

    id: int
    content: str
    label: Optional[str] = None
    pinned: bool = False
    thumbnail: Optional[str] = None
    time: Optional[float] = None
    # app id of the window it was copied in
    app: str = ""
    # The words found in a picture
    words: str = ""
    # A password: only kept in memory, until this time
    expires: Optional[float] = None
    # The user said it is not a password
    plain: bool = False

    def __post_init__(self):
        self.paths = file_paths(self.content)
        self.kind = kind_of(self.content, self.paths)
        self.secret = (
            self.expires is not None
            or not self.plain
            and not self.paths
            and looks_secret(self.content)
        )

    @property
    def image(self) -> Optional[str]:
        return self.paths[0] if self.kind == IMAGE else None


def file_paths(content: str) -> List[str]:
    """The files that ``content`` stands for, when all of them exist.

    Takes paths, ``file://`` addresses and the file managers' own format
    (``copy`` or ``cut`` on the first line).
    """
    lines = [line.strip() for line in content.strip().splitlines() if line.strip()]
    if len(lines) > 1 and lines[0] in ("copy", "cut"):
        lines = lines[1:]
    if not lines or len(lines) > 500:
        return []
    paths = []
    for line in lines:
        if line.startswith("file://"):
            line = unquote(urlsplit(line).path)
        elif not line.startswith("/"):
            return []
        if len(line) > 4096 or "\0" in line or not os.path.exists(line):
            return []
        paths.append(line)
    return paths


def is_link(text: str) -> bool:
    return bool(re.fullmatch(r"https?://[^\s/]+\.?[^\s]*", text.strip()))


def kind_of(content: str, paths: Sequence[str] = ()) -> str:
    if paths:
        kind = mimetypes.guess_type(paths[0])[0] or ""
        return IMAGE if len(paths) == 1 and kind.startswith("image/") else FILES
    text = content.strip()
    if is_link(text):
        return LINK
    if parse_color(text):
        return COLOR
    return CODE if looks_like_code(text) else TEXT


def looks_like_code(text: str) -> bool:
    lines = [line for line in text[:4000].splitlines() if line.strip()]
    if not lines:
        return False
    if pretty_json(text) or _DEFINITION.search(text[:4000]):
        return True
    if len(lines) == 1:
        line = lines[0]
        if _COMMAND.match(line):
            return not _PROSE.search(line)
        return bool(
            re.search(
                r"[;{}]\s*$|^\s*(#include|import \w+$)|=>|^[\w.]+\([^()]*\)$", line
            )
        )
    hits = sum(bool(_CODE_LINE.search(line) or _COMMAND.match(line)) for line in lines)
    return hits >= max(2, len(lines) * 0.3)


def looks_secret(text: str) -> bool:
    """Is this a password or an access token?

    Rather no than yes: names, paths, versions and ids are copied all day, and
    what is taken for a password is forgotten.
    """
    text = text.strip()
    if _TOKEN.match(text):
        return True
    if not 10 <= len(text) <= 128 or re.search(r"\s", text):
        return False
    if is_link(text) or parse_color(text) or re.match(r"^\S+@\S+\.\w+$", text):
        return False
    if re.fullmatch(r"[0-9a-fA-F-]+", text) or "://" in text:
        return False
    # Paths, file names, versions, code, identifiers
    if re.search(r"[(){}<>\[\];=`\"']|^[~./]|/.*/|\.\w{1,5}$|\d\.\d|::|->", text):
        return False
    kinds = [
        1 if c.islower() else 2 if c.isupper() else 3 if c.isdigit() else 4
        for c in text
    ]
    marks = {c for c in text if c in string.punctuation}
    if not {1, 2, 3} <= set(kinds):
        return False
    changes = sum(a != b for a, b in zip(kinds, kinds[1:])) / (len(text) - 1)
    if marks - set("-_./:,+"):
        return changes >= 0.3
    return len(text) >= 14 and changes >= 0.45 and kinds.count(3) >= 3


# Changing a text


def without_tracking(link: str) -> str:
    """The same address without the parameters that only follow the visitor."""
    parts = urlsplit(link.strip())
    host = parts.netloc.lower()

    def tracks(name: str) -> bool:
        sites = _ONLY_ON.get(name)
        if sites and not any(host == s or host.endswith("." + s) for s in sites):
            return False
        return bool(_TRACKING.match(name))

    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(name, value) for name, value in pairs if not tracks(name)]
    if len(kept) == len(pairs):
        return link.strip()
    return urlunsplit(parts._replace(query=urlencode(kept)))


def one_line(text: str) -> str:
    return " ".join(text.split())


def pretty_json(text: str) -> Optional[str]:
    """The text as indented JSON, None when it isn't a JSON object or list."""
    text = text.strip()
    if text[:1] not in ("{", "[") or len(text) > 200_000:
        return None
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (ValueError, RecursionError):
        return None


def parse_color(text: str) -> Optional[Tuple[int, int, int]]:
    """``#rgb``, ``#rrggbb``, ``#rrggbbaa``, ``rgb()``, ``rgba()`` and ``hsl()``."""
    text = text.strip()
    found = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", text)
    if found:
        digits = found.group(1)
        if len(digits) == 3:
            digits = "".join(d * 2 for d in digits)
        return tuple(int(digits[i : i + 2], 16) for i in (0, 2, 4))
    found = re.fullmatch(
        r"(rgb|hsl)a?\(\s*([\d.]+)(?:deg)?[\s,]+([\d.]+)%?[\s,]+([\d.]+)%?"
        r"(?:\s*[,/]\s*[\d.]+%?)?\s*\)",
        text,
        re.I,
    )
    if not found:
        return None
    try:
        a, b, c = (float(v) for v in found.groups()[1:])
    except ValueError:
        return None
    if found.group(1).lower() == "rgb":
        return (int(a), int(b), int(c)) if max(a, b, c) <= 255 else None
    if a > 360 or b > 100 or c > 100:
        return None
    rgb = colorsys.hls_to_rgb(a / 360, c / 100, b / 100)
    return tuple(round(v * 255) for v in rgb)


def color_forms(rgb: Tuple[int, int, int]) -> List[str]:
    """The color as HEX, RGB and HSL."""
    red, green, blue = rgb
    hue, light, full = colorsys.rgb_to_hls(red / 255, green / 255, blue / 255)
    return [
        f"#{red:02X}{green:02X}{blue:02X}",
        f"rgb({red}, {green}, {blue})",
        f"hsl({round(hue * 360)}, {round(full * 100)}%, {round(light * 100)}%)",
    ]


# Showing it


def title_of(clip: Clip, limit: int, now: Optional[float] = None) -> str:
    if clip.label:
        return clip.label
    if clip.secret:
        return "•" * 12
    if clip.kind == IMAGE:
        name = os.path.basename(clip.image)
        return "Image" if re.match(r"clip_\d+\.png$", name) else name
    if clip.kind == FILES:
        name = os.path.basename(clip.paths[0].rstrip("/")) or "/"
        more = len(clip.paths) - 1
        return f"{name} and {more} more" if more else name
    text = clip.content.strip()
    if clip.kind == LINK:
        text = re.sub(r"^https?://(www\.)?", "", text).rstrip("/")
    for line in text.splitlines():
        if line.strip():
            return line.strip()[: max(1, limit)]
    return "(empty)"


def group_of(clip: Clip, now: Optional[float] = None) -> str:
    """The heading an entry stands under."""
    if clip.pinned:
        return "Pinned"
    now = time.time() if now is None else now
    then = clip.time or 0
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    if time.strftime("%Y-%m-%d", time.localtime(then)) == today:
        return "Today"
    yesterday = time.strftime("%Y-%m-%d", time.localtime(now - 86400))
    if time.strftime("%Y-%m-%d", time.localtime(then)) == yesterday:
        return "Yesterday"
    return "Earlier"


def matches(clip: Clip, query: str, app_name: str) -> bool:
    """Every word of the query is in the text, the name, the app or the picture.

    A hidden password is not searched, or typing would give it away.
    """
    text = "" if clip.secret else clip.content
    pile = "\n".join((text, clip.label or "", clip.app, app_name, clip.words)).lower()
    return all(word in pile for word in query.lower().split())


def joined(clips: Sequence[Clip]) -> str:
    """Several entries as one text: one on each line, pictures by their words."""
    texts = [clip.words if clip.kind == IMAGE else clip.content for clip in clips]
    return "\n".join(text.strip("\n") for text in texts if text.strip())


# Pasting

_TERMINALS = re.compile(
    r"kitty|\bfoot(client)?\b|alacritty|wezterm|ghostty|konsole|term(inal|inator|ite)?\b|xterm|"
    r"gnome\.console|kgx|ptyxis|tilix|\brio\b|blackbox|contour|fluxvt|yakuake|guake",
    re.I,
)


def is_terminal(app_id: str, more_terminals: str = "") -> bool:
    own = more_terminals.lower().replace(",", " ").split()
    return bool(_TERMINALS.search(app_id)) or app_id.lower() in own


def paste_key(app_id: str, more_terminals: str = "") -> str:
    """The keys that paste in an app: terminals keep Ctrl+V for themselves."""
    return "ctrl+shift+v" if is_terminal(app_id, more_terminals) else "ctrl+v"
