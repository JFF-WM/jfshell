import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[4] / "src" / "plugins"


def _names(path, start):
    text = (SRC / path).read_text()
    block = re.search(re.escape(start) + r"\s*\((.*?)\n\s*\)", text, re.DOTALL).group(1)
    return set(re.findall(r'"([a-z-]+)"', block))


def test_the_event_manager_passes_on_what_the_desktop_follows():
    wanted = _names("extra/desktop/desktop.py", "VISIBILITY_EVENTS =")
    passed = _names("core/event_manager.py", "EVENTS =")
    assert "output-changed" in wanted
    assert wanted | {"view-geometry-changed"} <= passed
