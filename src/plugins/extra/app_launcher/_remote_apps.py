import hashlib
import os
from pathlib import Path


class RemoteApps:
    """Looks for apps on Flathub."""

    # Results whose icon is downloaded, and so the most that are of use.
    MAX_HITS = 6

    def __init__(self, pkg_helper):
        self.pkg_helper = pkg_helper

    def search(self, query: str) -> list[dict]:
        """The first results, each with its icon in ``_local_icon`` (or None).

        Downloads: run it in a thread.
        """
        import requests

        hits = self.pkg_helper.search_flathub(query)[: self.MAX_HITS]
        icon_cache = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "jfshell_icons"
        icon_cache.mkdir(parents=True, exist_ok=True)
        for hit in hits:
            hit["_local_icon"] = None
            url = hit.get("icon")
            if not url:
                continue
            path = icon_cache / f"{hashlib.md5(url.encode()).hexdigest()}.png"
            try:
                if not path.exists():
                    reply = requests.get(url, timeout=5)
                    reply.raise_for_status()
                    path.write_bytes(reply.content)
                hit["_local_icon"] = str(path)
            except Exception:
                continue
        return hits
