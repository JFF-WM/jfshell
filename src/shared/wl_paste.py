"""Reads the clipboard with wl-paste, which works without the keyboard focus."""

import os
import shutil
import subprocess
from typing import List

TIMEOUT = 10


def available() -> bool:
    return shutil.which("wl-paste") is not None


def child_env() -> dict:
    # Meant for the panel alone
    return {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}


def offered_types() -> List[str]:
    reply = subprocess.run(
        ["wl-paste", "--list-types"], capture_output=True, env=child_env(), timeout=TIMEOUT
    )
    return reply.stdout.decode("utf-8", "replace").split("\n")


def read(kind: str) -> bytes:
    reply = subprocess.run(
        ["wl-paste", "--no-newline", "--type", kind],
        capture_output=True,
        env=child_env(),
        timeout=TIMEOUT,
    )
    return reply.stdout if reply.returncode == 0 else b""
