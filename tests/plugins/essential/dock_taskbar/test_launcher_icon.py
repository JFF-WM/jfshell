"""The launcher keeps its size and place when its icon changes."""

import logging
from types import SimpleNamespace

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from src.plugins.essential.dock_taskbar._ui import DockTaskbarUI  # noqa: E402
from src.plugins.extra.app_launcher._own_icon import FOLDER, ICONS  # noqa: E402
from src.shared.theme_mode import DARK, LIGHT  # noqa: E402


@pytest.mark.parametrize("style", ["badge", "dots"])
def test_another_icon_has_the_same_size_and_place(style):
    if not Gtk.init_check():
        pytest.skip("no display")
    Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
        str(FOLDER)
    )
    button = Gtk.Button(icon_name=ICONS[DARK])
    plugin = SimpleNamespace(
        plugins={"app_launcher": SimpleNamespace(appmenu=button)},
        position="bottom",
        dock=Gtk.Box(),
        logger=logging.getLogger(__name__),
    )
    ui = DockTaskbarUI.__new__(DockTaskbarUI)
    ui.plugin = plugin
    ui.config = SimpleNamespace(indicator_style=style, icon_size=36)
    ui.attach_launcher()
    ui._refresh_launcher(plugin)
    before = button.launcher_image
    size = button.measure(Gtk.Orientation.HORIZONTAL, -1).natural
    assert before.measure(Gtk.Orientation.HORIZONTAL, -1).natural == 36

    ui.show_launcher_icon(plugin, ICONS[LIGHT])

    image = button.launcher_image
    assert image is not before
    assert button.get_child().get_first_child() is image
    assert before.get_parent() is None
    assert image.measure(Gtk.Orientation.HORIZONTAL, -1).natural == 36
    assert button.measure(Gtk.Orientation.HORIZONTAL, -1).natural == size
