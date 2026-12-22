"""Places a small window by the clock of the single panel, where its popovers open."""

from src.core.create_panel import get_monitor_info, get_target_monitor
from src.core.panel_mode import POPOVER_GAP


def place_beside_clock(layer_shell, window, box, config_handler) -> None:
    """Anchors a layer window above the right end of the panel, on its monitor.

    ``box`` is what the window shows. The room around it is inside the window, for
    its shadow.
    """
    for side in (layer_shell.Edge.BOTTOM, layer_shell.Edge.RIGHT):
        layer_shell.set_anchor(window, side, True)
    for side in ("start", "end", "top", "bottom"):
        getattr(box, f"set_margin_{side}")(POPOVER_GAP)
    target = get_target_monitor(config_handler.config_data, get_monitor_info())
    if target and target.get("monitor"):
        layer_shell.set_monitor(window, target["monitor"])
