from types import SimpleNamespace

import pytest

from src.plugins.extra.app_launcher import app_launcher as module
from src.plugins.extra.app_launcher._own_icon import FOLDER, ICONS
from src.shared.theme_mode import DARK, LIGHT


def icon_for(main_icon, mode):
    it = SimpleNamespace(main_icon=main_icon, icon_name=main_icon)
    return module.get_plugin_class().icon_for(it, mode)


def test_there_is_an_icon_for_each_mode():
    assert all((FOLDER / f"{name}.svg").is_file() for name in ICONS.values())


@pytest.mark.parametrize("mode", [DARK, LIGHT])
def test_the_icon_is_the_one_of_the_mode(mode):
    assert icon_for(ICONS[DARK], mode) == ICONS[mode]


@pytest.mark.parametrize("mode", [DARK, LIGHT])
def test_a_chosen_icon_stays(mode):
    assert icon_for("start-here", mode) == "start-here"
