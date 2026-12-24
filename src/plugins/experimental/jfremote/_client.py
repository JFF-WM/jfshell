"""jfremote's admin API on 127.0.0.1. Blocking: call it from a thread."""

import http.cookiejar
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple



from src.shared.i18n import tr

from ._server import read_admin_info

TIMEOUT = 4.0

Reply = Tuple[bool, Any]


class AdminClient:
    """Signs in with the link in admin.json, then keeps the session."""

    def __init__(self, state_dir):
        self.state_dir = state_dir
        self._lock = threading.Lock()
        self._cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self._cookies),
        )
        self._base = ""
        self._csrf: Optional[str] = None

    def get(self, path: str) -> Reply:
        return self.request("GET", path)

    def post(self, path: str, payload: Optional[Dict[str, Any]] = None) -> Reply:
        return self.request("POST", path, payload or {})

    def request(
        self, method: str, path: str, payload: Optional[Dict[str, Any]] = None
    ) -> Reply:
        """``(True, reply)`` or ``(False, what went wrong)``."""
        with self._lock:
            return self._request(method, path, payload, retry=True)

    def _sign_in(self) -> Reply:
        info = read_admin_info(self.state_dir)
        if info is None:
            return False, ""
        parsed = urllib.parse.urlsplit(info["url"])
        if parsed.scheme != "http" or not parsed.netloc:
            return False, tr("jfremote's admin.json has no usable address")
        self._base = f"{parsed.scheme}://{parsed.netloc}"
        self._cookies.clear()
        self._csrf = None
        try:
            with self._opener.open(info["url"], timeout=TIMEOUT) as reply:
                page = reply.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            text = error.read().decode("utf-8", errors="replace").strip()
            return False, text or tr(
                "jfremote answered with error {code}", code=error.code
            )
        except Exception as error:
            return False, tr("jfremote does not answer: {error}", error=error)
        found = re.search(r'<meta\s+name="csrf"\s+content="([^"]+)"', page)
        if not found:
            return False, tr("jfremote's admin page looks different than expected")
        self._csrf = found.group(1)
        return True, ""

    def _request(self, method, path, payload, retry) -> Reply:
        if not self._csrf:
            ok, error = self._sign_in()
            if not ok:
                return False, error
        headers = {
            "Accept": "application/json",
            "Origin": self._base,
            "X-Admin-Csrf": self._csrf,
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self._base + path, data=data, headers=headers, method=method
        )
        try:
            with self._opener.open(request, timeout=TIMEOUT) as reply:
                raw = reply.read().decode("utf-8").strip()
                return True, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            if error.code in (401, 403) and retry:
                self._csrf = None
                return self._request(method, path, payload, retry=False)
            raw = error.read().decode("utf-8", errors="replace").strip()
            try:
                return False, str(json.loads(raw)["error"])
            except (ValueError, KeyError, TypeError):
                return False, raw or tr(
                    "jfremote answered with error {code}", code=error.code
                )
        except Exception as error:
            self._csrf = None
            if retry and method == "GET":
                # It was turned off, or started again on another port.
                return self._request(method, path, payload, retry=False)
            return False, tr("jfremote does not answer: {error}", error=error)
