import re
from pathlib import Path

from src.shared import icon_theme

SRC = Path(__file__).parents[2] / "src"
# not interface icons: the launcher's own logo
OWN = {"jff-start-symbolic"}


def test_every_icon_the_code_names_is_answered():
    named = set()
    for path in [*SRC.rglob("*.py"), *SRC.rglob("*.kdl")]:
        named |= set(re.findall(r"""["']([A-Za-z0-9._-]+-symbolic)["']""", path.read_text()))
    named = {n for n in named if not n.startswith(("tabler-", "-"))}
    assert sorted(named - set(icon_theme.aliases()) - OWN) == []


def test_states_have_their_own_icons():
    table = icon_theme.aliases()
    assert table["audio-volume-muted-symbolic"] == "volume-off"
    assert table["network-wireless-signal-weak-symbolic"] == "wifi-1"
    assert table["battery-level-60-symbolic"] == "battery-3"
    assert table["battery-caution-charging-symbolic"] == "battery-charging"


def test_theme_inherits_the_users_and_every_link_works(tmp_path):
    name = icon_theme.write_theme(tmp_path, "Papirus Dark")
    assert name == "jfshell-tabler-Papirus-Dark"
    assert "Inherits=Papirus Dark,Adwaita,hicolor" in (tmp_path / name / "index.theme").read_text()
    links = list((tmp_path / name / "scalable/actions").iterdir())
    assert len(links) == len(icon_theme.aliases())
    assert [link.name for link in links if not link.is_file()] == []
