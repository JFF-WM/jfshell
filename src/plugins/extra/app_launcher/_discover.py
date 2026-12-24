"""The lists of Flathub: trending, popular, new and updated apps."""

import colorsys
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.shared.i18n import tr



API = "https://flathub.org/api/v2/collection"
# Name in the API, title
LISTS = (
    ("trending", tr("Trending")),
    ("popular", tr("Popular")),
    ("recently-added", tr("New", ctx="apps")),
    ("recently-updated", tr("Updated", ctx="apps")),
)
PER_LIST = 36
FRESH_SECONDS = 6 * 3600
ICONS_KEPT_SECONDS = 30 * 86400
KEPT_FIELDS = ("app_id", "name", "summary", "icon", "developer_name")
DEFAULT_COLOUR = "#3a4a66"


def clean_hits(hits: Any) -> List[Dict]:
    """What the launcher needs of the answer of the API."""
    found = []
    for hit in hits if isinstance(hits, list) else []:
        if not isinstance(hit, dict) or not hit.get("app_id"):
            continue
        kept = {key: hit.get(key) or "" for key in KEPT_FIELDS}
        kept["name"] = kept["name"] or kept["app_id"]
        kept["verified"] = hit.get("verification_verified") is True
        found.append(kept)
    return found


def card_colour(pixels: Sequence[Tuple[int, int, int, int]]) -> str:
    """A deep colour for a card, from the RGBA pixels of its icon.

    The most common hue wins, vivid pixels counting more. White text has to be
    readable on it, so it is always dark; an icon without colour gives a slate.
    """
    weights = [0.0] * 12
    sums = [[0.0, 0.0] for _ in weights]  # hue, saturation
    for red, green, blue, alpha in pixels:
        if alpha < 128:
            continue
        hue, lightness, saturation = colorsys.rgb_to_hls(
            red / 255, green / 255, blue / 255
        )
        # Near black and near white have a hue, but nobody sees it.
        weight = saturation * (1 - abs(2 * lightness - 1))
        if weight < 0.12:
            continue
        bucket = int(hue * 12) % 12
        weights[bucket] += weight
        sums[bucket][0] += hue * weight
        sums[bucket][1] += saturation * weight
    total = max(weights)
    if total <= len(pixels) * 0.02:
        return DEFAULT_COLOUR
    hue, saturation = (value / total for value in sums[weights.index(total)])
    # Yellow and green look brighter than blue at the same lightness.
    lightness = 0.26 if 0.1 < hue < 0.5 else 0.34
    red, green, blue = colorsys.hls_to_rgb(hue, lightness, min(saturation, 0.62))
    return "#" + "".join(f"{round(part * 255):02x}" for part in (red, green, blue))


def icon_colour(path: str) -> str:
    from gi.repository import GdkPixbuf

    try:
        image = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 32, 32, True)
        image = image.add_alpha(False, 0, 0, 0)
    except Exception:  # GLib.Error: not a picture
        return DEFAULT_COLOUR
    data, stride = image.get_pixels(), image.get_rowstride()
    return card_colour(
        [
            tuple(data[y * stride + x * 4 : y * stride + x * 4 + 4])
            for y in range(image.get_height())
            for x in range(image.get_width())
        ]
    )


class Discover:
    """Keeps the lists on disk, so the launcher has them at once and offline.

    ``saved`` and ``fetch`` read files or the network: run them in a thread.
    """

    def __init__(self, logger, folder: str):
        self.folder = Path(folder)
        self.logger = logger

    def saved(self, name: str) -> Tuple[List[Dict], bool]:
        """The list as it was last, and whether it is still fresh."""
        try:
            found = json.loads((self.folder / f"{name}.json").read_text())
            age = time.time() - found["time"]
            return found["hits"], 0 <= age < FRESH_SECONDS
        except (OSError, ValueError, KeyError, TypeError):
            return [], False

    def fetch(self, name: str) -> Optional[List[Dict]]:
        """The list from Flathub with its icons, None when that did not work."""
        import requests

        try:
            reply = requests.get(
                f"{API}/{name}", params={"page": 1, "per_page": PER_LIST}, timeout=10
            )
            reply.raise_for_status()
            hits = clean_hits(reply.json().get("hits"))
            if not hits:
                return None
            icons = self.folder / "icons"
            icons.mkdir(parents=True, exist_ok=True)
            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(lambda hit: self._add_icon(hit, icons), hits))
            text = json.dumps({"time": time.time(), "hits": hits})
            part = self.folder / f"{name}.json.part"
            part.write_text(text)
            part.replace(self.folder / f"{name}.json")
            self._prune(icons)
            return hits
        except Exception as e:
            self.logger.warning(f"AppLauncher: no {name} list from Flathub: {e}")
            return None

    def _add_icon(self, hit: Dict, icons: Path) -> None:
        import requests

        hit["_local_icon"], hit["colour"] = None, DEFAULT_COLOUR
        if not hit["icon"]:
            return
        path = icons / f"{hashlib.md5(hit['icon'].encode()).hexdigest()}.png"
        try:
            if path.exists():
                path.touch()  # still in use
            else:
                reply = requests.get(hit["icon"], timeout=10)
                reply.raise_for_status()
                path.write_bytes(reply.content)
        except Exception as e:
            self.logger.debug(f"AppLauncher: no icon of {hit['app_id']}: {e}")
            return
        hit["_local_icon"] = str(path)
        hit["colour"] = icon_colour(str(path))

    @staticmethod
    def _prune(icons: Path) -> None:
        old = time.time() - ICONS_KEPT_SECONDS
        for path in icons.iterdir():
            if path.stat().st_mtime < old:
                path.unlink(missing_ok=True)
