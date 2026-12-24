import subprocess
import sys

import pytest

from src.shared import i18n

PO = """
msgid ""
msgstr "Plural-Forms: nplurals=2; plural=(n > 1);\\n"

msgid "Open"
msgstr "Abrir"

msgctxt "folder"
msgid "Home"
msgstr "Pasta \\"pessoal\\""

#: src/a.py
msgid ""
"In {n} parts\\n"
"and lines"
msgstr ""
"Em {n} partes\\n"
"e linhas"

msgid "{n} app"
msgid_plural "{n} apps"
msgstr[0] "{n} aplicativo"
msgstr[1] "{n} aplicativos"

#, fuzzy
msgid "Close"
msgstr "Abrir"

msgid "New"
msgstr ""
"""


@pytest.fixture
def portuguese(monkeypatch):
    monkeypatch.setattr(i18n, "_catalog", i18n.Catalog(i18n.parse_po(PO)))


def test_translated(portuguese):
    assert i18n.tr("Open") == "Abrir"
    assert i18n.tr("Home", ctx="folder") == 'Pasta "pessoal"'
    assert i18n.tr("In {n} parts\nand lines", n=2) == "Em 2 partes\ne linhas"


def test_without_a_translation_it_is_english(portuguese):
    assert i18n.tr("Home") == "Home"
    assert i18n.tr("New") == "New"
    assert i18n.tr("Close") == "Close"  # a guess of msgmerge
    assert i18n.tr("50% {off}") == "50% {off}"
    assert i18n.trn("{n} row", "{n} rows", 1) == "1 row"
    assert i18n.trn("{n} row", "{n} rows", 0) == "0 rows"


def test_plurals_follow_the_rule_of_the_language(portuguese):
    words = [i18n.trn("{n} app", "{n} apps", n) for n in (0, 1, 2)]
    assert words == ["0 aplicativo", "1 aplicativo", "2 aplicativos"]


@pytest.mark.parametrize(
    "env, languages",
    [
        ({"LANG": "pt_BR.UTF-8"}, ["pt_BR"]),
        ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "pt_BR.UTF-8"}, ["pt_BR"]),
        ({"LANG": "pt_BR.UTF-8", "LC_ALL": "C.UTF-8"}, []),
        ({"LANG": "en_US.UTF-8", "LANGUAGE": "pt_BR:en"}, ["pt_BR", "en"]),
        ({"LANG": "pt_BR.UTF-8", "LC_TIME": "en_US.UTF-8"}, ["pt_BR"]),
    ],
)
def test_the_language_of_the_system(env, languages):
    assert i18n.wanted_languages(env) == languages


def test_a_session_without_a_language_takes_the_one_of_the_system(tmp_path):
    file = tmp_path / "locale.conf"
    assert i18n.wanted_languages({}, str(file)) == []
    file.write_text('LANG="pt_BR.UTF-8"\nLC_TIME=en_US.UTF-8\n')
    assert i18n.wanted_languages({}, str(file)) == ["pt_BR"]


def test_the_nearest_file(tmp_path):
    (tmp_path / "pt_BR.po").touch()
    names = lambda *wanted: getattr(i18n.find_file(list(wanted), tmp_path), "stem", None)  # noqa: E731
    assert names("pt_BR") == names("pt_PT") == names("pt") == "pt_BR"
    assert names("de_DE", "pt_BR") == "pt_BR"
    assert names("en_US", "pt_BR") is None
    assert names("de_DE") is None


def test_every_text_is_translated():
    check = [sys.executable, "tools/update_po.py", "--check"]
    done = subprocess.run(check, cwd=i18n.FOLDER.parent, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
